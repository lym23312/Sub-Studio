import argparse
import asyncio
import gzip
import io
import json
import os
import tempfile
import time
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from PIL import Image
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Route

import edits
from blueprint import DEFAULT_GAME, LIMIT
from campaign_import import CampaignImports
from game_ui import crop_png
from installation import BASE, editor_port, service_id
from renderer import Renderer
from studio import NO_DOCUMENT, Conflict, Studio

WEB = BASE / "web"


def packed(data):
    return gzip.compress(
        json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode(),
        compresslevel=1,
        mtime=0,
    )


class LocalEditor:
    def __init__(self, game, port, projects=None, *, extracted=None, desktop=None):
        self.game, self.port, self.projects = game, port, projects
        self.extracted, self.desktop = extracted, desktop
        self.studio = None
        self.error = ""
        self.catalog_data = self.scene_data = None
        self.last_access = time.monotonic()
        self.renderer = Renderer(port)
        self.installation = service_id()
        self.requests = 0
        self.stopping = False

    def create_server(self, idle=0):
        self.server = uvicorn.Server(
            uvicorn.Config(
                self.app(idle),
                host="127.0.0.1",
                port=self.port,
                access_log=False,
                log_level="warning",
                use_colors=False,
                ws="none",
                timeout_graceful_shutdown=5,
            )
        )
        return self.server

    async def init(self):
        try:
            studio = await run_in_threadpool(Studio, self.game, self.projects, self.extracted)
            self.campaigns = CampaignImports(studio, self.desktop)
            self.studio = studio
        except Exception as exc:
            self.error = str(exc)
            raise

    def json(self, request, blob):
        if "gzip" not in request.headers.get("accept-encoding", ""):
            return Response(gzip.decompress(blob), media_type="application/json")
        return Response(
            blob,
            media_type="application/json",
            headers={"Content-Encoding": "gzip", "Vary": "Accept-Encoding"},
        )

    async def guard(self, request, call_next):
        host = request.headers.get("host")
        if host not in (f"127.0.0.1:{self.port}", f"localhost:{self.port}") or (
            request.headers.get("origin") and request.headers.get("origin") != f"http://{host}"
        ):
            return JSONResponse({"error": "只接受本机编辑器的请求"}, status_code=403)
        if self.stopping:
            return JSONResponse({"error": "编辑服务正在退出。"}, status_code=503)
        self.last_access = time.monotonic()
        if not self.studio and request.url.path.startswith(("/api", "/texture/", "/preview/", "/hud/")):
            return JSONResponse({"error": self.error or "正在加载游戏和模组"}, status_code=503)
        self.requests += 1
        try:
            response = await call_next(request)
        except Conflict as exc:
            return JSONResponse({"error": str(exc)}, status_code=409)
        except (KeyError, IndexError, TypeError, ValueError, OSError, OverflowError) as exc:
            return JSONResponse({"error": str(exc) or "参数不完整"}, status_code=400)
        finally:
            self.requests -= 1
        response.headers.setdefault("Cache-Control", "no-store")
        response.headers.update(
            {
                "X-Content-Type-Options": "nosniff",
                "X-Frame-Options": "DENY",
                "Cross-Origin-Resource-Policy": "same-origin",
                "Content-Security-Policy": "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'",
            }
        )
        return response

    def health(self, request):
        return JSONResponse(
            dict(
                service="SubStudio",
                installation=self.installation,
                ready=self.studio is not None,
                error=self.error,
                pid=os.getpid(),
                dirty=self.studio.status()["dirty"] if self.studio else False,
            )
        )

    async def stop_for_update(self, request):
        if "origin" in request.headers or request.headers.get("x-substudio-installation") != self.installation:
            return Response(status_code=403)
        if self.requests != 1 or self.studio.root is not None:
            return Response(status_code=409)
        self.stopping = True
        self.server.should_exit = True
        return Response(status_code=204)

    def catalog(self, request):
        studio = self.studio
        with studio.lock:
            if not self.catalog_data or self.catalog_data[0] != studio.catalog_revision:
                catalog = studio.catalog
                blob = packed(
                    dict(
                        revision=studio.catalog_revision,
                        prefabs=catalog.prefabs,
                        metadataIntegers=edits._META_INTEGERS,
                        colors=catalog.colors,
                        connectors=catalog.connector_sprites,
                        guiStyles=catalog.gui.styles,
                        guiFonts=catalog.gui.font_urls,
                        packages=catalog.packages,
                        warnings=catalog.warnings,
                        rooms={k: v for k, v in catalog.texts.items() if k.startswith("roomname.")},
                    )
                )
                self.catalog_data = studio.catalog_revision, blob
            return self.json(request, self.catalog_data[1])

    async def upload_save(self, request):
        names = request.query_params.getlist("name")
        if len(names) != 1 or Path(names[0]).name != names[0] or Path(names[0]).suffix.lower() != ".save":
            raise ValueError("请选中一份存档")
        if request.headers.get("content-type") != "application/octet-stream":
            return JSONResponse({"error": "请选择 .save 存档文件。"}, status_code=415)
        with tempfile.TemporaryDirectory(prefix="SubStudio-Import-") as folder:
            path = Path(folder) / "campaign.save"
            with path.open("xb") as upload:
                async for chunk in request.stream():
                    if upload.tell() + len(chunk) > LIMIT:
                        return JSONResponse({"error": "存档超过 512 MiB。"}, status_code=413)
                    upload.write(chunk)
            info = await run_in_threadpool(self.campaigns.inspect, path, names[0])
        return JSONResponse(info)

    async def campaign(self, request):
        token = request.path_params["token"]
        if request.method == "DELETE":
            await run_in_threadpool(self.campaigns.cancel, token)
            return Response(status_code=204)
        if request.method in ("GET", "HEAD"):
            data = await run_in_threadpool(self.campaigns.preview, token)
            return self.json(request, await run_in_threadpool(packed, data))
        if request.headers.get("content-type", "").split(";", 1)[0] != "application/json":
            return JSONResponse({"error": "需要 JSON 请求"}, status_code=415)
        args = await request.json()
        if not isinstance(args, dict):
            raise ValueError("请选择提取位置。")
        return JSONResponse(await run_in_threadpool(self.campaigns.extract, token, args.get("destination")))

    async def api(self, request):
        if request.headers.get("content-type", "").split(";", 1)[0] != "application/json":
            return JSONResponse({"error": "需要 JSON 请求"}, status_code=415)
        if int(request.headers.get("content-length", "0")) > LIMIT:
            return JSONResponse({"error": "请求过大"}, status_code=413)
        args = await request.json()
        if not isinstance(args, dict):
            raise ValueError("请求必须为 JSON 对象。")
        if args.get("action") == "snapshot":
            state = await run_in_threadpool(self.studio.dispatch, {"action": "status"})
            if not (state["hasDocument"] or args.get("key") or args.get("module") or args.get("assemblyKey")
                    or args.get("data") or args.get("campaign") or args.get("mode") == "palette"):
                raise ValueError(NO_DOCUMENT)
            if "operations" in args or "session" in args or "revision" in args:
                if args.get("session") != state["session"] or args.get("revision") != state["revision"]:
                    raise Conflict("截图针对的蓝图版本已改变，请重新读取。")
            result = await self.renderer.render(
                dict(args, session=state["session"], revision=state["revision"])
            )
            latest = await run_in_threadpool(self.studio.dispatch, {"action": "status"})
            if (
                latest["revision"] != state["revision"]
                or latest["catalogRevision"] != state["catalogRevision"]
            ):
                raise Conflict("绘制期间蓝图或资源已更改，请重新读取。")
            return JSONResponse(result)
        return await run_in_threadpool(self.handle, request, args)

    def handle(self, request, args):
        studio = self.studio
        if (args.get("action") == "scene" and not args.get("main")
                and not any(key in args for key in ("operations", "trace", "scope"))):
            with studio.lock:
                key = (
                    studio.revision,
                    studio.focus_serial,
                    studio.catalog_revision,
                    studio.preferences.revision,
                    studio.clipboard.info["token"] if studio.clipboard else None,
                )
                if not self.scene_data or self.scene_data[0] != key:
                    self.scene_data = key, packed(studio.dispatch(args))
                return self.json(request, self.scene_data[1])
        data = studio.dispatch(args)
        if isinstance(data, bytes):
            return Response(data, media_type="application/octet-stream")
        if args["action"] in ("status", "view", "focus"):
            return JSONResponse(data)
        return self.json(request, packed(data))

    def hud(self,request):
        assets=self.studio.catalog.gui
        key=request.path_params["key"]
        headers={"Cache-Control":"private, max-age=3600"}
        if key in assets.fonts:
            path=assets.fonts[key]
            return FileResponse(path,media_type="font/"+path.suffix[1:].lower(),headers=headers)
        if key not in assets.assets:return Response(status_code=404)
        return Response(crop_png(*assets.assets[key]),media_type="image/png",headers=headers)

    def texture(self, request):
        custom = self.studio.textures.skins.get(request.path_params["key"])
        if custom:
            return Response(
                custom.png, media_type="image/png", headers={"Cache-Control": "private, no-cache"}
            )
        path = self.studio.catalog.textures.get(request.path_params["key"])
        if path is None or not path.is_file():
            return Response(status_code=404)
        headers = {"Cache-Control": "private, no-cache"}
        if path.suffix.lower() in {".dds", ".tga"}:
            buf = io.BytesIO()
            with Image.open(path) as image:
                image.save(buf, format="PNG")
            return Response(buf.getvalue(), media_type="image/png", headers=headers)
        return FileResponse(path, headers=headers)

    def preview(self, request):
        with self.studio.lock:
            self.studio.index.result()
            data = self.studio.library.preview(request.path_params["key"])
        return Response(data, media_type="image/png", headers={"Cache-Control": "private, max-age=30"})

    def web(self, request):
        name = request.path_params.get("file", "index.html")
        directory = WEB / "vendor" if request.url.path.startswith("/vendor/") else WEB
        path = directory / name
        if (
            path.suffix not in {".html", ".css", ".js", ".svg", ".webp"}
            or path.resolve().parent != directory
            or not path.is_file()
        ):
            return Response(status_code=404)
        mime = {".js": "application/javascript", ".css": "text/css", ".svg": "image/svg+xml"}.get(path.suffix)
        return FileResponse(path, media_type=mime)

    def app(self, timeout):
        @asynccontextmanager
        async def lifespan(app):
            startup = asyncio.create_task(self.init())

            async def idle():
                while True:
                    await asyncio.sleep(30)
                    await self.renderer.release_idle()
                    if (
                        timeout
                        and time.monotonic() - self.last_access > timeout
                        and (not self.studio or not self.studio.status()["dirty"])
                    ):
                        self.server.should_exit = True
                        return

            watchdog = asyncio.create_task(idle())
            try:
                yield
            finally:
                watchdog.cancel()
                startup.cancel()
                await asyncio.gather(watchdog, startup, return_exceptions=True)
                await self.renderer.close()
                if self.studio:
                    self.studio.pool.shutdown(wait=False, cancel_futures=True)

        routes = [
            Route("/health", self.health),
            Route("/api/update/exit", self.stop_for_update, methods=["POST"]),
            Route("/api/catalog", self.catalog),
            Route("/api/campaign", self.upload_save, methods=["POST"]),
            Route("/api/campaign/{token}", self.campaign, methods=["GET", "POST", "DELETE"]),
            Route("/api", self.api, methods=["POST"]),
            Route("/texture/{key}", self.texture),
            Route("/hud/{key}", self.hud),
            Route("/preview/{key}", self.preview),
            Route("/", self.web),
            Route("/vendor/{file}", self.web),
            Route("/{file}", self.web),
        ]
        app = Starlette(routes=routes, lifespan=lifespan)
        app.add_middleware(BaseHTTPMiddleware, dispatch=self.guard)
        return app


def main():
    parser = argparse.ArgumentParser(description="SubStudio · Barotrauma 蓝图编辑服务")
    parser.add_argument("--game", type=Path, default=Path(os.environ.get("BAROTRAUMA_DIR", DEFAULT_GAME)))
    parser.add_argument("--projects", type=Path)
    parser.add_argument("--port", type=int)
    parser.add_argument(
        "--idle", type=int, default=0, help="无请求且没有待保存修改时的退出秒数，0 表示保持运行"
    )
    args = parser.parse_args()
    editor = LocalEditor(args.game, editor_port(args.port), args.projects)
    editor.create_server(args.idle).run()


if __name__ == "__main__":
    main()
