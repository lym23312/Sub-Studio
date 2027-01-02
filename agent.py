import argparse
import asyncio
import base64
import gzip
import http.client
import json
import os
import subprocess
import sys
import time
from io import BytesIO
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlencode
from zipfile import is_zipfile

from blueprint import atomic_save
from installation import BASE, editor_port, service_id
from operation_help import lookup

TEXTURES = (".png", ".jpg", ".jpeg", ".webp", ".bmp")
Mode = Literal["agent", "design", "rooms", "wires", "paths", "clean"]
AnalysisMode = Literal["coverage", "trace", "wire"]
SnapshotMode = Literal[Mode, "palette", "circuit", AnalysisMode]
GenerationTarget = Literal["both", "hulls", "waypoints"]
GenerationMode = Literal["rooms", "paths", "agent"]
System = Literal[
    "pumps",
    "power",
    "navigation",
    "air",
    "weapons",
    "access",
    "storage",
    "sensors",
    "logic",
    "lighting",
    "workshop",
]
Kind = Literal[
    "Player", "Shuttle", "Outpost", "OutpostModule", "BeaconStation", "Wreck", "Ruin", "AIControlled"
]
MODES = {
    "agent": "实体编号与引线",
    "design": "设计",
    "rooms": "舱室与间隙",
    "wires": "接线",
    "paths": "路径点",
    "clean": "纯净预览",
    "palette": "部件候选图集",
    "circuit": "电路盒内部",
    "coverage": "炮塔射界分析",
    "trace": "追踪信号或电力来源",
    "wire": "只看一根电线",
}
INSTRUCTIONS = (
    "玩家说“这些”时先调用 selection，只在 state=ready 时使用其 ids，pinned 为明确提供的选区。不要把空选区当作全艇。"
    "用 history 查当前蓝图近期修改，details=true 返回字段和接线差异，注意省略和淘汰计数。"
    "用 help(query='改接电线') 找操作，help(operation='rewire') 查单项示例。用 properties(id=274,component='Pump') 核对可写字段。"
    "优先调用 survey 看舱室分布和功能系统，或按任务一次取得匹配设备、参数、接线和位置图。"
    "例如 survey(room='压载舱',system='pumps',side='right')。复用响应中的 session 和 revision。"
    "overview 可查当前文档状态与玩家视野，snapshot 查看蓝图。"
    "用 generate 预览并补全舱室、间隙和船员路径点。"
    "用 analyze(mode='coverage') 查盲区及预留炮座，传 hypothetical 试装。analyze(mode='trace',ids=[设备或线号]) 反查来源。image=false 只取数据。"
    "用 edit 批量排布、镜像、整理电路、设置走线和属性；analyze 可带同一批 operations 先看改动效果。"
    "用 inspect(ids=[盒号]) 读电路盒，snapshot(mode='circuit',ids=[盒号]) 看盒内图。edit 支持 circuit 操作。"
    "用 editor_settings 读取或按要求调整编辑器的吸附、排列及电路整理偏好。"
    "hasDocument=false 时可用 search(source='library') 选图，再用 document(open) 打开，或用 document(new) 新建。"
    "snapshot(mode='clean',lighting=true) 预览灯光，lightTime 指定预览秒数。"
    "用 survey(system='weapons') 查炮塔的 turret.limits，snapshot(ids=[炮塔编号]) 查看射界。"
    "用 transform 同时旋转或缩放整组选区，内部电线的节点和炮塔射界随选区变换。"
    "通过 search、inspect 定位对象，使用稳定的整数 ID 编辑。"
    "跨蓝图复制先用 copy_selection 冻结选区，切换到目标蓝图后，用新版本和原 clipboard.token 预演 paste。"
    "用 module 保存或插入常用组合。module(action='list',source='game') 查游戏组合，传 assemblyKey 预览或插入。"
    "向容器补货先查 slot_capacity，再用 stock 新建一叠或 contain 移动已有物品。"
    "预览其他蓝图时先查 library，再将蓝图库中的 key 传给 snapshot，不会切换当前文档。"
    "添加部件前可以先查 prefabs，再将候选 key 传给 snapshot(mode='palette',keys=[...]) 查看实物。"
    "游戏坐标 X 向右，Y 向上，rect 为 [左,上,宽,高]。"
    "将 operations 交给 snapshot 预览图像或 edit(dryRun=true,impact=true) 核对直接、连带变化和诊断，"
    "确认后以相同 session、revision 和操作调用 edit(dryRun=false)，再截图复核。"
    "需要玩家在编辑器审阅时改用 propose，可传 selectionToken。用 proposal_status(id) 查结果，切勿另行提交或自动重试。"
    "用 annotate 在画布上临时解释设备、端口或建议接线，不修改蓝图，不移动视野。"
    "遇到版本冲突请重读现状。编辑示例见 overview(section='schema')。"
    "可选用本机服务的 /?agent=1 直接操作带标签的画布。普通桌面界面不显示 Agent 开关。"
    "自定义图片先用 import_texture 暂存，再用 add 放置装饰，或用 skin 为单件物品或结构更换外观。"
    "extract_submarine(path) 预览单人或联机战役的主艇。明确要求提取时才指定 destination 为 desktop 或 local。"
    "用 overview(section='mods') 读取已安装内容包。apply_mods 默认只改编辑器，玩家明确要求同步游戏时才设置 writeGame=true。"
    "用 overview(section='diagnose') 检查舱室、路径点和接线，修复后复查。"
    "保存前用 save_options 读取售价、初始配备或港口建设条件。单独保存或导出关联艇时给 document 传 scope=关联艇序号，从 0 起。"
    "港口模块用 document 的 publish 或导出 ZIP。"
    "issues 为待处理项，unimportantIssues 是玩家标为不重要的检查项，默认保留玩家的设计。"
    "只有明确要求持久化时才调用 document 的 save、export 或 publish。"
)
GENERATION = (
    "按舱壁和门补全舱室（hulls）、船员路径点（waypoints）或两者（both）。默认预演全图，mode 可选 rooms、paths、agent。\n"
    "rect=[左,上,宽,高] 按舱室中心选区，路径点须在框内。把 result.generation.rooms 中不需要的 rect 放入 excludeHulls 再预演。\n"
    "gaps=false 跳过门和平台的间隙。spacing 为 60 至 200 的整数。exterior=true 加艇外路径，仅限全图。\n"
    "默认保留已有路径。rebuildPaths=true 重建普通路径点，保留角色等生成点。image=false 可省去预览图。\n"
    "对比 result.generation.checks 的 before 和 after，核对 warnings、result.newIssues 和预览图。沿用原参数和版本传 dryRun=false 提交。"
)


def schema():
    stamp = {"session": "<overview.session>", "revision": 1}
    batch = [
        {"op": "add", "identifier": "button", "x": -128, "y": 64, "as": "switch"},
        {"op": "add", "identifier": "pump", "x": 16, "y": 64, "as": "pump"},
        {"op": "set", "id": "pump", "component": "Pump", "index": 0, "attrs": {"MaxFlow": 150}},
        {"op": "connect", "from": ["switch", "signal_out"], "to": ["pump", "toggle"], "wire": "redwire"},
    ]
    return {
        "guide": INSTRUCTIONS,
        "coordinates": "矩形以左上角为原点，中心为 [x+w/2,y-h/2]。位置取整数。"
        "路径点 x,y 是 16×16 矩形的左上角，中心为 [x+8,y-8]。修改前按当前 scope 检查 ID。",
        "modes": MODES,
        "saveOptions": [
            {"action": "save_options"},
            {"action": "save_options", "scope": 0},
            {"action": "save_options", **stamp, "ship": {"price": 25000, "ismanuallyoutfitted": True}},
            {"action": "save_options", **stamp, "harbor": {
                "enabled": True, "category": "medical", "price": 680, "timeStepsToBuild": 3,
                "materials": [{"item": "steel", "amount": 5}], "requiredResearch": "sterilefacilities",
                "maxCountPerCategory": 2,
            }},
        ],
        "canvas": f"http://127.0.0.1:{editor_port()}/?agent=1",
        "survey": [
            {"action": "survey"},
            {"action": "survey", "room": "压载舱", "side": "right", "system": "pumps", "out": "泵房.png"},
            {"action": "survey", "ids": [274], "details": True},
            {"action": "survey", "room": "指挥室", "system": "navigation"},
            {"action": "survey", "system": "weapons", "details": False},
            {"action": "survey", "q": "燃料棒", "contained": True},
        ],
        "read": [
            {"action": "overview"},
            {"action": "status"},
            {"action": "diagnose"},
            {"action": "packages"},
            {"action": "mods"},
            {"action": "library", "kind": "Shuttle", "limit": 10},
            {"action": "prefabs", "q": "水泵", "details": True, "limit": 5},
            {"action": "find", "kind": "Item", "q": "pump", "contained": False},
            {"action": "find", "point": [-900, 90]},
            {"action": "inspect", "ids": [154], "depth": 1, "xml": True},
            {"action": "capacity", "container": 212, "index": 0, "slot": 0, "identifier": "steel"},
            {"action": "snapshot", "mode": "agent", "ids": [154]},
            {"action": "snapshot", "mode": "palette", "keys": ["reactor1", "junctionbox", "pump"]},
            {"action": "snapshot", "mode": "clean", "key": "<library.items[].key>"},
            {"action": "snapshot", "mode": "clean", "lighting": True, "lightTime": 0.25},
        ],
        "versions": "以下 session、revision 和 ID 仅为示例，运行前替换为当前值。"
        "每次提交、切换文档或作用域、撤销、重做、保存和重载后请使用返回的新版本。",
        "mods": {
            "action": "apply_mods",
            **stamp,
            "token": "<mods.token>",
            "enabled": ["<所需普通包的 key，按完整加载顺序排列>"],
            "writeGame": False,
        },
        "preview": {
            "action": "snapshot",
            **stamp,
            "mode": "agent",
            "rect": [-224, 144, 544, 272],
            "operations": batch,
        },
        "turret": {
            "guide": "RotationLimits 使用从正右方顺时针递增的角度，终点减起点为 0 至 360 度。"
            "例如 [315,405] 跨过正右方，中心角为 360 度，射界宽 90 度。两端相同表示固定方向。",
            "preview": {
                "action": "snapshot",
                **stamp,
                "mode": "agent",
                "ids": [4],
                "operations": [
                    {"op": "set", "id": 4, "component": "Turret", "attrs": {"RotationLimits": [315, 405]}}
                ],
            },
        },
        "circuitBox": {
            "inspect": {"action": "inspect", "ids": [707]},
            "view": {"action": "snapshot", "mode": "circuit", "ids": [707]},
            "coordinates": "盒内原点在中心，X 向右，Y 向上，两轴范围 -4096 到 4096。元件使用实体 ID 或批内别名，接盒外端口用盒号。断线和标签用盒内编号 local。",
            "operations": [
                {"op": "add", "identifier": "circuitbox", "as": "box", "x": 0, "y": 0},
                {"op": "circuit", "id": "box", "action": "add", "identifier": "delaycomponent",
                 "position": [-96, 0], "as": "delay"},
                {"op": "set", "id": "delay", "component": "DelayComponent", "attrs": {"Delay": 2}},
                {"op": "circuit", "id": "box", "action": "connect", "from": ["box", "signal_in0"],
                 "to": ["delay", "signal_in"], "wire": "greenwire"},
                {"op": "circuit", "id": "box", "action": "connect", "from": ["delay", "signal_out"],
                 "to": ["box", "signal_out0"], "wire": "redwire"},
                {"op": "circuit", "id": "box", "action": "rename", "pin": "signal_out0", "value": "延时输出"},
            ],
            "examples": [
                {"op": "circuit", "id": 707, "action": "move", "component": 847, "position": [50, 300]},
                {"op": "circuit", "id": 707, "action": "disconnect", "local": 0},
                {"op": "circuit", "id": 707, "action": "remove", "component": 847},
                {"op": "circuit", "id": 707, "action": "label", "position": [20, 520], "header": "静音模式"},
                {"op": "circuit", "id": 707, "action": "remove_label", "local": 0},
            ],
        },
        "clipboard": {
            "copy": {"action": "copy", "ids": [240, 267], **stamp},
            "paste": {"op": "paste", "clipboard": "<copy.clipboard.token>", "x": 480, "y": -160},
            "placement": "整组选区的中心落在 x,y。省略两者保留原坐标。切换蓝图后使用目标蓝图的会话和版本。",
        },
        "modules": {
            "guide": "组合保留内部接线、库存、贴图和相对位置，externalWires 是排除的外接线数量。写入需传 dryRun=false，删除还需要预演返回的 module.token。",
            "save": {"action": "module_save", **stamp, "name": "水泵控制", "ids": [240, 267], "description": "按钮与水泵"},
            "list": {"action": "module_list"},
            "game": {"action": "module_list", "source": "game", "q": "气闸"},
            "file": {"action": "module_list", "path": "物品组合.xml"},
            "assemblyPreview": {"action": "snapshot", "assemblyKey": "<items[].key>", "mode": "design"},
            "import": {"action": "module_import", **stamp, "path": "物品组合.xml", "name": "自动舱门", "dryRun": True},
            "gameInsert": {"action": "module_insert", **stamp, "assemblyKey": "<items[].key>", "token": "<items[].token>", "x": 480, "y": -160},
            "get": {"action": "module_get", "name": "水泵控制"},
            "preview": {"action": "snapshot", "mode": "wires", "module": "水泵控制"},
            "insert": {"action": "module_insert", **stamp, "name": "水泵控制", "x": 480, "y": -160, "dryRun": True},
            "paste": {"op": "paste", "module": "水泵控制", "token": "<module.token>", "x": 480, "y": -160},
            "delete": {"action": "module_delete", "name": "水泵控制"},
        },
        "edit": {"action": "edit", **stamp, "dryRun": True, "label": "添加按键与水泵", "operations": batch},
        "generate": {
            "guide": GENERATION,
            "preview": {"action": "generate", **stamp, "target": "both", "out": "舱室与路径.png"},
            "operations": [{"op": "generate", "target": "both", "spacing": 100}],
        },
        "hull": {
            "guide": "HULL 对应游戏的 Hull 舱室，定义空气和水的范围。墙体与外壳需用 Structure 放置。"
            "相邻舱室的矩形可以接壤，避免重叠。Gap 横跨舱室边界，horizontal=true 表示连通左右两侧。"
            "带 Door 组件的门会自动建立关联的 Gap。用 rooms 视图核对，inspect 的 depth 可查询相邻舱室。",
            "operations": [
                {"op": "add", "kind": "Hull", "rect": [-320, 160, 320, 160], "attrs": {"RoomName": "泵房"}},
                {"op": "add", "kind": "Hull", "rect": [0, 160, 320, 160], "attrs": {"RoomName": "设备间"}},
                {"op": "add", "kind": "Gap", "rect": [-8, 144, 16, 128], "attrs": {"horizontal": True}},
            ],
        },
        "appearance": {
            "guide": "CLI 的 texture 或 MCP 的 import_texture 只暂存图像。支持 PNG、JPEG、WebP 和 BMP。"
            "独立装饰省略 base。给单件物品或结构换外观时，base 填原部件的 key。"
            "将返回的 key 和版本带入后续请求，先用 snapshot 预览。示例中的单件操作分别执行。",
            "decoration": {"action": "texture", **stamp, "path": "标志.png", "name": "舱门标志"},
            "place": {"op": "add", "identifier": "<decoration.key>", "x": 16, "y": 64},
            "replacement": {
                "action": "texture",
                **stamp,
                "path": "水泵.png",
                "base": "pump",
                "name": "水泵外观",
            },
            "apply": {"op": "skin", "id": 273, "key": "<replacement.key>"},
            "restore": {"op": "skin", "id": 273, "key": None},
            "addAndApply": [
                {"op": "add", "identifier": "pump", "x": 16, "y": 64, "as": "newPump"},
                {"op": "skin", "id": "newPump", "key": "<replacement.key>"},
            ],
        },
        "design": {
            "wiring": "wireGrid 是当前艇 8 像素接线网格的横纵偏移。inspect 返回 wireAnchor，端口有独立落点时用 wireAnchors[端口名]。沿旧线布线请保留原始坐标，via 指定折点，nodes 指定完整路径。",
            "coverage": {"action":"analyze","mode":"coverage","image":False},
            "trial": {"action":"analyze","mode":"coverage","hypothetical":{"2":"coilgun"},"image":False},
            "trace": {"action":"analyze","mode":"trace","ids":[274],"pin":"power_in","image":False},
            "wire": {"action":"analyze","mode":"wire","ids":[24],"out":"线路.png"},
            "align": {"op":"arrange","ids":[12,18,27],"mode":"top","reference":"first"},
            "distribute": {"op":"arrange","ids":[12,18,27],"mode":"distributeX","basis":"gaps","spacing":16},
            "center": {"op":"arrange","ids":[12,18],"mode":"center","reference":"room","axis":"both"},
            "mirror": {"op":"mirror","ids":[12,18],"axis":"x","position":320},
            "circuit": {"op":"arrange_circuit","ids":[12,18,27],"columnGap":64,"rowGap":32,"route":True},
            "wirePath": {"op":"route","ids":[24,25],"via":{"y":-160},"attrs":{"Layer":"控制线","HiddenInGame":True}},
            "wireLook": {"op":"route","id":24,"attrs":{"SpriteDepth":0.96},"wireAttrs":{"UseSpriteDepth":True,"Width":0.2}},
            "settings": {"op":"set","ids":[12,18],"component":"DelayComponent","attrs":{"Delay":1.5}},
        },
        "operationExamples": [
            {"op": "add", "kind": "Hull", "rect": [0, 160, 320, 160], "attrs": {"RoomName": "泵房"}},
            {"op": "add", "kind": "Gap", "rect": [320, 144, 16, 128]},
            {"op": "add", "kind": "WayPoint", "x": 32, "y": 16, "attrs": {"spawn": "Human"}},
            {"op": "move", "ids": [154], "dx": 16, "dy": 0},
            {"op": "transform", "ids": [154, 274], "rotation": 15, "scale": 1.2},
            {"op": "set", "id": 154, "attrs": {"Rotation": 15, "SpriteColor": [230, 240, 255, 255]}},
            {"op": "duplicate", "ids": [154], "dx": 320, "dy": 0},
            {"op": "route", "id": 24, "nodes": [[-1432, -272], [-1408, -272]]},
            {"op": "rewire", "id": 557, "from": [240, "power"], "to": [252, "power"]},
            {"op": "link", "from": 154, "to": 155, "remove": False},
            {"op": "stock", "identifier": "steel", "count": 4, "container": 212, "index": 0, "slot": 0},
            {"op": "contain", "id": 655, "container": 212, "index": 0, "slot": 0},
            {"op": "contain", "id": 655, "container": None},
            {"op": "remove", "ids": [90], "cascade": False},
            {"op": "meta", "attrs": {"description": "主控与排水系统检修"}},
        ],
        "campaign": [
            {"action": "extract_submarine", "path": "战役.save"},
            {"action": "extract_submarine", "path": "战役.save", "destination": "desktop"},
            {"action": "extract_submarine", "path": "存档文件夹", "destination": "local"},
        ],
        "document": [
            {"action": "focus", **stamp, "ids": [154], "mode": "agent"},
            {"action": "open", **stamp, "key": "<library.items[].key>"},
            {"action": "new", **stamp, "kind": "Player", "name": "设计一号"},
            {"action": "import", **stamp, "path": "输入.sub"},
            {"action": "scope", **stamp, "scope": -1},
            {"action": "snapshot", **stamp, "scope": 0, "mode": "clean"},
            {"action": "export", **stamp, "scope": 0, "path": "穿梭艇.sub"},
            {"action": "replace_linked", **stamp, "scope": 0, "key": "<library.items[].key>"},
            {"action": "replace_linked", **stamp, "scope": 0, "key": "<library.items[].key>",
             "token": "<预演返回的 token>", "dryRun": False},
            {"action": "save", **stamp, "name": "设计一号"},
            {"action": "export", **stamp, "path": "独立导出.sub"},
            {"action": "export", **stamp, "path": "带贴图的蓝图.zip"},
            {"action": "publish", **stamp, "name": "设计一号", "update": False},
            *({"action": action, **stamp} for action in ("undo", "redo", "reload", "close")),
        ],
        "notes": [
            "CLI 调用 snapshot 时用 --out 指定 PNG 路径。MCP 的 snapshot 直接返回图片及坐标映射。",
            "edit 预演传 dryRun=true，提交传 dryRun=false。as 为本批次内新增对象的别名。",
            "连接前以 inspect 或 prefabs(details=true) 返回的 pins[].name 为准。槽位和组件序号从 0 开始。",
            "scope=-1 为主艇，0 起对应 linked 数组。save、export、publish 省略 scope 时保存整艇，传入关联艇序号时只保存该艇。",
            "save 保存到 Projects，所用贴图保存在同名 .assets/Skins 目录。replace_linked 用 key 或 .sub 路径 path，可用 port 指定新艇的对接口 ID。",
            "export 按路径扩展名选择 .sub 或 .zip。使用自定义贴图时请导出 .zip。"
            "publish 导出至 LocalMods。update=true 先预览替换；用户确认后用原参数及返回的 confirmation 再提交。",
        ],
    }


def _stamp(data):
    if not data.get("session") or type(data.get("revision")) is not int:
        raise ValueError("请先执行 overview，并显式提供当前 session 和整数 revision。")
    return data["session"], data["revision"]


def _check_version(request, state):
    if _stamp(request) != _stamp(state):
        raise ValueError("会话或蓝图版本已变化。请重新读取 overview 和 snapshot，核对后再操作。")


def _file(path, *extensions):
    if not path or Path(path).suffix.lower() not in extensions:
        raise ValueError(f"请指定 {' 或 '.join(extensions)} 文件路径。")
    return Path(path).resolve()


def _campaign_save(path):
    if isinstance(path, str) and path.strip():
        source = Path(path)
        files = source.rglob("*.save", case_sensitive=False) if source.is_dir() else (source,)
        saves = (p for p in files if p.suffix.lower() == ".save" and p.is_file())
        save = next(saves, None)
        if save is not None and next(saves, None) is None:
            return save
    raise ValueError("请选中一份存档")


def _assembly_file(path):
    from modules import LIMIT

    source = _file(path, ".xml")
    if not source.is_file():
        raise ValueError("请选择游戏物品组合 XML 文件。")
    with source.open("rb") as stream:
        raw = stream.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError("组合文件超过 64 MiB。")
    return {"data": base64.b64encode(raw).decode("ascii"), "filename": source.name}


def _prepare_transfer(data):
    if data["action"] in ("module_delete", "module_save") and "path" in data:
        raise ValueError("请用 import 导入物品组合，游戏文件只读。")
    if data["action"] in ("module_list", "module_get", "module_import", "module_insert") and "path" in data:
        data.update(_assembly_file(data.pop("path")))
    if data["action"] == "snapshot" and "assemblyPath" in data:
        data.update(_assembly_file(data.pop("assemblyPath")))
    if isinstance(data.get("operations"), list):
        operations = data["operations"].copy()
        for i, op in enumerate(operations):
            if isinstance(op, dict) and op.get("op") == "paste" and "assemblyPath" in op:
                item = op.copy()
                item.update(_assembly_file(item.pop("assemblyPath")))
                operations[i] = item
        data["operations"] = operations
    if data["action"] in ("import", "replace_linked", "texture") and "path" in data:
        extensions = TEXTURES if data["action"] == "texture" else (".sub",)
        source = _file(data.pop("path"), *extensions)
        data["data"] = base64.b64encode(source.read_bytes()).decode("ascii")
    if data["action"] == "export":
        target = _file(data.pop("path", None), ".sub", ".zip")
        data["pack"] = target.suffix.lower() == ".zip"
        if target.exists():
            raise FileExistsError(f"导出目标已存在，请指定新文件名。{target}")
        return target


def _compact(values):
    return {key: value for key, value in values.items() if value is not None}


class Client:
    def __init__(self, port=None, *, source="CLI"):
        self.source = source
        self.port = editor_port(port)
        self.origin = f"http://127.0.0.1:{self.port}"
        self.installation = service_id()
        self.lock = asyncio.Lock()

    def _request(self, data=None):
        if data is not None:
            if data["action"] in (
                "edit", "undo", "redo", "save_options", "save", "publish", "module_insert", "propose", "replace_linked"
            ):
                data = dict(data, by=self.source)
            return self._send("POST", "/api", data)
        health = self._send("GET", "/health")
        if health.get("service") != "SubStudio":
            raise RuntimeError(f"{self.origin} 未运行 SubStudio 服务。")
        if health.get("installation") != self.installation:
            raise RuntimeError("正在运行其他版本或目录的 SubStudio。请保存并关闭原编辑服务，或另设 SUBSTUDIO_PORT。")
        return health

    def _send(self, method, path, data=None):
        timeout = 6 if method == "GET" else 90
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            headers = {"Accept-Encoding": "gzip"}
            body = data
            if isinstance(data, dict):
                headers["Content-Type"] = "application/json"
                body = json.dumps(data, ensure_ascii=False, allow_nan=False).encode()
            elif body is not None:
                headers["Content-Type"] = "application/octet-stream"
            conn.request(method, path, body, headers)
            response = conn.getresponse()
            raw = response.read()
            if response.status == 204 and method == "DELETE":
                return None
            if response.getheader("Content-Encoding") == "gzip":
                raw = gzip.decompress(raw)
            if response.status == 200 and isinstance(data, dict) and data.get("action") == "export":
                return raw
            if "application/json" not in response.getheader("Content-Type", ""):
                raise RuntimeError(
                    f"{self.origin} 返回 HTTP {response.status}，请确认该端口由 SubStudio 使用。"
                )
            result = json.loads(raw)
            if response.status != 200:
                raise ValueError(result.get("error") or f"HTTP {response.status}")
            return result
        finally:
            conn.close()

    def _extract_submarine(self, source, destination):
        with source.open("rb") as stream:
            info = self._send("POST", "/api/campaign?" + urlencode({"name": source.name}), stream)
        path = "/api/campaign/" + info.pop("token")
        result = None
        try:
            if destination is None:
                return info
            result = self._send("POST", path, {"destination": destination})
            return dict(result, save=info["save"], mode=info["mode"], destination=destination)
        finally:
            if result is None:
                self._send("DELETE", path)

    async def _ready(self):
        started = None
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            try:
                health = await asyncio.to_thread(self._request)
            except ConnectionRefusedError:
                if started is None:
                    started = subprocess.Popen(
                        [
                            sys.executable,
                            "-E",
                            "-s",
                            "-B",
                            "-X",
                            "utf8",
                            "server.py",
                            "--port",
                            str(self.port),
                            "--idle",
                            "600",
                        ],
                        cwd=BASE,
                        creationflags=subprocess.CREATE_NO_WINDOW,
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                elif started.poll() is not None:
                    raise RuntimeError(
                        f"本地服务启动失败，退出码 {started.returncode}。请检查游戏目录和依赖。"
                    )
            else:
                if health.get("error"):
                    raise RuntimeError(health["error"])
                if health.get("ready"):
                    return
            await asyncio.sleep(0.2)
        raise TimeoutError(f"等待 {self.origin} 加载超时。")

    async def _render(self, options, state):
        session, revision = _stamp(state)
        result = await asyncio.to_thread(
            self._request, dict(options, action="snapshot", session=session, revision=revision)
        )
        result.update(session=session, mode=options.get("mode", "agent"))
        if "key" in options:
            result.update(
                key=options["key"],
                scope=-1,
                note="当前文档保持不变。请先用此 key 打开蓝图，再检查或编辑图中的实体 ID。",
            )
        if options.get("image") is False:
            return result
        if result["mode"] == "palette":
            result["legend"] = "labels 中 key 为部件库键，point 为格子中心像素，x,y,w,h 为格子范围。"
        elif result["mode"] == "survey" or result.get("panels"):
            result["pixelToWorld"] = (
                "用 point 所在 panels 的 x,y,w,h 定位分图。X=rect[0]+(u-x)/zoom，Y=rect[1]-(v-y)/zoom。"
            )
        else:
            result["pixelToWorld"] = {
                "origin": result["rect"][:2],
                "unitsPerPixel": 1 / result["zoom"],
                "formula": "X=rect[0]+u/zoom, Y=rect[1]-v/zoom",
                "labels": "point 为引线指向的像素 [u,v]，x,y,w,h 为标签框。精确位置用 inspect(ids) 读取。",
            }
            if result["mode"] == "circuit":
                result["pixelToWorld"]["labels"] = "position 为盒内坐标，point 和 pins 为截图像素。两侧端口使用电路盒 ID。"
        return result

    async def _generate(self, data):
        stamp = {key: data.pop(key) for key in ("session", "revision")}
        dry = data.pop("dryRun")
        image = data.pop("image", dry)
        mode = data.pop("mode", "paths" if data.get("target") == "waypoints" else "rooms")
        data.pop("action")
        operations = [dict(data, op="generate")]
        report = {}
        if image:
            report = await self._render(dict(mode=mode, operations=operations), stamp)
            report["legend"] = (
                "青色编号对应候选舱室，橙色框表示间隙，绿色表示新路径。"
                "灰色路径保留，红叉和红色虚线表示移除，灰色虚框表示排除的舱室。"
            )
        if not image or not dry:
            request = dict(action="edit", **stamp, operations=operations, dryRun=dry, label="生成")
            response = await asyncio.to_thread(self._request, request)
            fields = ("session", "revision", "scope", "canUndo", "dirty", "result")
            report.update({key: response[key] for key in fields})
        result = report["result"]
        result["counts"] = {key: len(result.pop(key)) for key in ("created", "changed", "deleted")}
        result.pop("aliases", None)
        result.pop("removed", None)
        result["generation"].pop("addedLinks", None)
        result["generation"].pop("removedWaypoints", None)
        return report

    async def call(self, request):
        if not isinstance(request, dict) or not isinstance(request.get("action"), str):
            raise ValueError("请求应为含有 action 的 JSON 对象。")
        data = request.copy()
        action = data["action"]
        if action == "schema":
            return schema()
        if action == "help":
            return lookup(schema() if data.get("operation") else None, data.get("query", ""), data.get("operation"))
        if "hypothetical" in data and (action not in ("analyze","snapshot") or data.get("mode")!="coverage"):
            raise ValueError("试装仅适用于 coverage 射界分析")
        if action == "analyze":
            if data.get("mode") not in ("coverage","trace","wire"):
                raise ValueError("mode 应为 coverage、trace 或 wire")
            if not isinstance(data.setdefault("image",True),bool):
                raise ValueError("image 应为布尔值")
            if data.get("pin") is not None and data["mode"] != "trace":
                raise ValueError("仅追踪来源时可指定 pin")
            action = "trace" if data["mode"] == "trace" and not data["image"] and not data.get("key") else "snapshot"
            data["action"] = action
        if action == "extract_submarine":
            destination = data.get("destination")
            if destination not in (None, "desktop", "local"):
                raise ValueError("请选择桌面或本地 Mod。")
            source = await asyncio.to_thread(_campaign_save, data.get("path"))
            async with self.lock:
                await self._ready()
                return await asyncio.to_thread(self._extract_submarine, source, destination)
        scope = data.get("scope", -1)
        if type(scope) is not int or scope < -1:
            raise ValueError("scope 应为 -1 或从 0 开始的关联艇序号。")
        if action == "scope" and "scope" not in data:
            raise ValueError("请指定编辑目标，scope=-1 为主艇，0 起为关联艇。")
        if action == "replace_linked":
            if scope < 0:
                raise ValueError("请用 scope 指定要替换的关联艇序号。")
            if sum(k in data for k in ("key", "path", "data")) != 1:
                raise ValueError("请选择一个蓝图库 key 或 .sub 文件路径。")
            if data.get("dryRun") is False and not data.get("token"):
                raise ValueError("请先预演替换，再带上返回的 token 提交。")
        if action == "save_options" and scope >= 0 and any(k in data for k in ("ship", "harbor", "description")):
            raise ValueError("关联艇设置请在单独保存或导出时一并提交。")
        if action == "snapshot":
            sources = sum(("key" in data, "module" in data, "assemblyKey" in data or "assemblyPath" in data))
            if "scope" in data and (sources or data.get("main") or data.get("mode") == "palette"):
                raise ValueError("scope 仅用于预览当前文档的主艇或关联艇。")
            if sources > 1 or (sources and ("operations" in data or data.get("mode") == "palette")):
                raise ValueError("请单独预览蓝图库文件或组合。")
        readonly = {
            "settings",
            "save_options",
            "trace",
            "survey",
            "selection",
            "proposal_status",
            "history",
            "properties",
            "overview",
            "status",
            "inspect",
            "capacity",
            "find",
            "prefabs",
            "library",
            "peek",
            "diagnose",
            "packages",
            "mods",
            "scene",
            "snapshot",
            "module_list",
            "module_get",
        }
        if (
            (action not in readonly and action != "module_delete")
            or "operations" in data
            or (action == "settings" and "changes" in data)
            or (action == "save_options" and any(k in data for k in ("ship", "harbor", "description")))
        ):
            _stamp(data)
        if action in (
            "edit", "generate", "save_options", "replace_linked", "module_save", "module_insert", "module_import", "module_delete"
        ) and not isinstance(data.setdefault("dryRun", True), bool):
            raise ValueError("dryRun 应为布尔值。使用 true 预演，false 提交。")
        if action == "snapshot" and data.get("mode") == "palette":
            keys = data.get("keys")
            if not isinstance(keys, list) or not 1 <= len(keys) <= 24:
                raise ValueError("palette 需要 1 至 24 个 prefabs 结果中的 key。")
        target = _prepare_transfer(data)
        async with self.lock:
            await self._ready()
            if action == "generate":
                return await self._generate(data)
            if action in ("survey", "selection"):
                report = await asyncio.to_thread(self._request, data)
                if data.get("image") and (report.get("items") or report.get("rooms")):
                    picture = await self._render(dict(mode="survey", report=report), report)
                    report["png"] = picture.pop("png")
                    report["picture"] = picture
                return report
            if action in ("snapshot", "save", "publish", "export"):
                state = await asyncio.to_thread(self._request, {"action": "status"})
                if "session" in data or "revision" in data:
                    _check_version(data, state)
                if action == "snapshot":
                    if "scope" in data and scope != state["scope"] and "operations" in data:
                        raise ValueError("请先切换到目标艇再预演修改。")
                    return await self._render(data, state)
                if "preview" not in data and (scope >= 0 or state["mainKind"] in ("Player", "Shuttle")):
                    source = {"scope": scope} if scope >= 0 else {"main": True}
                    clean = await self._render(
                        {
                            **source,
                            "mode": "clean",
                            "width": 640,
                            "height": 360,
                            "transparent": True,
                            "pad": 0.035,
                        },
                        state,
                    )
                    data["preview"] = clean["png"]
            result = await asyncio.to_thread(self._request, data)
            if target is not None:
                if data["pack"] and not is_zipfile(BytesIO(result)):
                    raise ValueError("当前服务未返回 ZIP 包。请先保存现有编辑，再用支持贴图导出的服务重试。")
                atomic_save(target, result)
                return dict(
                    path=str(target), bytes=len(result), session=data["session"], revision=data["revision"], savedScope=scope
                )
            return result


def mcp_server():
    from mcp.server.fastmcp import FastMCP
    from mcp.types import CallToolResult, ImageContent, TextContent, ToolAnnotations
    from pydantic import StrictBool, StrictInt

    client = Client(source="MCP")
    app = FastMCP("SubStudio", instructions=INSTRUCTIONS, log_level="WARNING")
    read = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
    change = ToolAnnotations(readOnlyHint=False, openWorldHint=False)

    def illustrated(data):
        content = []
        if "png" in data:
            content.append(ImageContent(type="image", data=data.pop("png"), mimeType="image/png"))
        content.append(
            TextContent(type="text", text=json.dumps(data, ensure_ascii=False, separators=(",", ":")))
        )
        return CallToolResult(content=content, structuredContent=data)

    @app.tool(
        annotations=read,
        description=(
            "先读概览。返回文档、session、revision、舱室及相机。status 精简状态，diagnose 检查问题，\n"
            "packages 列出启用的 Mod，mods 列出所有已安装的 Mod、启用顺序和配置版本。schema 返回编辑操作和 JSON 示例。"
        ),
    )
    async def overview(
        section: Literal["overview", "status", "diagnose", "packages", "mods", "schema"] = "overview",
    ) -> dict[str, Any]:
        return await client.call({"action": section})

    @app.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False),
              description='替换本艇临时标注（最多12条，2分钟）。示例 items=[{"id":274,"pin":"power_in","label":"检查供电","to":{"id":328,"pin":"power"}}]。也可用 point=[x,y]，severity=info/warning。单传 clear=handle 清除。')
    async def annotate(session: str, revision: int, items: list[dict[str, Any]] | None = None,
                       clear: str | None = None) -> dict[str, Any]:
        return await client.call(_compact(dict(action="annotate", session=session, revision=revision,
                                               items=items, clear=clear)))

    @app.tool(annotations=change, description="将一批 edit 操作交给玩家在编辑器审阅，不提交。selectionToken 绑定选区。没有窗口时用普通预演。")
    async def propose(session: str, revision: int, operations: list[dict[str, Any]], label: str,
                      selectionToken: str | None = None) -> dict[str, Any]:
        return await client.call(_compact(dict(action="propose", session=session, revision=revision,
                                               operations=operations, label=label, selectionToken=selectionToken)))

    @app.tool(annotations=read, description="查询提案状态：pending/applied/rejected/stale/expired/failed。应用后返回提交版本。")
    async def proposal_status(id: str) -> dict[str, Any]:
        return await client.call(dict(action="proposal_status", id=id))

    @app.tool(annotations=read, description="按中英文关键词查找 edit 操作，或传 operation 查参数、约束和示例。required 中的数组表示至少选一项。")
    async def help(query: str = "", operation: str | None = None) -> dict[str, Any]:
        return await client.call(_compact(dict(action="help", query=query, operation=operation)))

    @app.tool(annotations=read, description="查对象或组件的 set 属性、默认值、限制。index 从 0 开始。key 限定字段，detail 附属性说明。")
    async def properties(id: int, component: str | None = None, index: int | None = None,
                         key: str | None = None, detail: bool = False) -> dict[str, Any]:
        return await client.call(_compact(dict(action="properties", id=id, component=component,
                                               index=index, key=key, detail=detail)))

    @app.tool(annotations=read, description="查本次打开蓝图的修改历史。entry 为指定版本；sinceRevision 含该版本。evicted 为已淘汰数。")
    async def history(source: Literal["MCP", "CLI", "界面", "未知"] | None = None,
                      ids: list[int] | None = None, entry: int | None = None, sinceRevision: int = 0,
                      details: bool = False, limit: int = 10) -> dict[str, Any]:
        return await client.call(_compact(dict(action="history", source=source, ids=ids, entry=entry,
                                               sinceRevision=sinceRevision, details=details, limit=limit)))

    @app.tool(annotations=read, description=(
        "读取玩家固定或最近上报的选区。只有 ready 可用，多个窗口不一致时请玩家固定。"
        "ids 为全部编号，items 分页；details 展开接线与诊断，image 附位置图。"
    ))
    async def selection(details: bool = False, image: bool = False, limit: int = 20, offset: int = 0) -> CallToolResult:
        return illustrated(await client.call(dict(
            action="selection", details=details, image=image, limit=limit, offset=offset,
        )))

    @app.tool(
        annotations=change,
        description=(
            "加载已安装的 Mod。先读 overview(section='mods')，提交其 session、revision、token 和完整有序的 key 列表。\n"
            "在 enabled 的基础上增删或排序，省略的 Mod 会停用，空列表仅留核心包。可传 gameEnabled 恢复游戏顺序。\n"
            "默认仅本次编辑会话生效，保留未保存的蓝图和撤销记录。只有玩家明确要求同步游戏配置时才设 writeGame=true。"
        ),
    )
    async def apply_mods(
        session: str, revision: int, token: str, enabled: list[str], writeGame: bool = False
    ) -> dict[str, Any]:
        return await client.call(
            dict(
                action="apply_mods",
                session=session,
                revision=revision,
                token=token,
                enabled=enabled,
                writeGame=writeGame,
            )
        )

    @app.tool(
        annotations=read,
        description=(
            "优先使用。空参数返回全艇舱室分布、通道和功能系统。带条件时一次返回匹配实体及位置图。\n"
            "例如 room='压载舱',side='right',system='pumps'。room 接受名称或 ID，side 按匹配舱室中心取最外侧，\n"
            "不指定 room 时按对象中心筛选。q 可用名称、组件、房间、标签、#编号。contained=true 查库存和所在格。\n"
            "少量目标自动附带直连端口、可用端口、潜在供电路径及关键组件设置。details=true 强制展开。\n"
            "system='weapons' 可查炮塔。items[].turret 包含射界 limits、跨度 span、中线角 center 和转轴游戏坐标 pivot。\n"
            "image=false 可省去图像。返回 session 与 revision 可以直接用于预演。"
        ),
    )
    async def survey(
        q: str = "",
        ids: list[int] | None = None,
        room: int | str | None = None,
        side: Literal["left", "right", "top", "bottom"] | None = None,
        system: System | None = None,
        kind: str | None = None,
        rect: list[float] | None = None,
        contained: bool | None = None,
        details: bool | None = None,
        image: bool = True,
        limit: int = 12,
        offset: int = 0,
    ) -> CallToolResult:
        data = await client.call(
            _compact(
                dict(
                    action="survey",
                    q=q,
                    ids=ids,
                    room=room,
                    side=side,
                    system=system,
                    kind=kind,
                    rect=rect,
                    contained=contained,
                    details=details,
                    image=image,
                    limit=limit,
                    offset=offset,
                )
            )
        )
        return illustrated(data)

    @app.tool(
        annotations=read,
        description=(
            "按中文名、identifier、标签等查找。entities 查当前蓝图，kind 可为 Item/Structure/Hull/Gap/WayPoint/Wire，\n"
            "room 为舱室 ID，可按 layer、rect=[左,上,宽,高]、point=[X,Y]、contained 筛选。\n"
            "prefabs 查启用的物品及结构，可按 category 和 package 筛选，details=true 返回引脚及槽位。\n"
            "library 查可打开的蓝图，可按 kind 和 origin 筛选，结果的 key 交给 document(open)。"
        ),
    )
    async def search(
        source: Literal["entities", "prefabs", "library"] = "entities",
        q: str = "",
        kind: str | None = None,
        room: int | None = None,
        layer: str | None = None,
        rect: list[float] | None = None,
        point: list[float] | None = None,
        contained: bool | None = None,
        category: str | None = None,
        package: str | None = None,
        details: bool = False,
        hidden: bool = False,
        origin: Literal["project", "local", "extracted", "mod", "vanilla"] | None = None,
        offset: int = 0,
        limit: int = 25,
    ) -> dict[str, Any]:
        args = dict(q=q, kind=kind, offset=offset, limit=limit)
        if source == "entities":
            args.update(action="find", room=room, layer=layer, rect=rect, point=point, contained=contained)
        elif source == "prefabs":
            args.update(action=source, category=category, package=package, details=details, hidden=hidden)
        else:
            args.update(action=source, source=origin)
        return await client.call(_compact(args))

    @app.tool(
        annotations=read,
        description=(
            "按实体 ID 读取精确坐标、属性、组件、端口、库存、关联和诊断。xml=true 返回原始 XML。\n"
            "电路盒的 circuit 包含元件 ID、端口和内部接线。射击参数见 components[].firing，可禁止的升级见 upgradeCategories。\n"
            "depth 默认 0，设为 1 至 4 可按层数展开连接网络或舱室邻接图。\n"
            "单个加工台或分解台用 recipes=true 展开 fabrication。q 搜索配方，ready 只看材料齐全的配方，\n"
            "offset 翻页，recipe 填配方 key，可查原料缺口、来源和产出。"
        ),
    )
    async def inspect(
        ids: list[int],
        xml: bool = False,
        depth: Literal[0, 1, 2, 3, 4] = 0,
        recipes: bool = False,
        q: str | None = None,
        recipe: str | None = None,
        ready: bool = False,
        offset: int = 0,
    ) -> dict[str, Any]:
        request = dict(action="inspect", ids=ids, xml=xml, depth=depth)
        if recipes or recipe is not None:
            request.update(_compact(dict(recipes=True, q=q, recipe=recipe, ready=ready, offset=offset)))
        return await client.call(request)

    @app.tool(
        annotations=read,
        description=(
            "查询指定槽位对一种物品的堆叠上限 limit、已有数量 used 和剩余空间 remaining。\n"
            "container 为容器实体 ID。index、slot 从 0 开始。新物品传 identifier，现有物品传 id，两者选一。\n"
            "stock 的 count 不得超过 remaining。返回的 session 和 revision 可供 edit 预演。"
        ),
    )
    async def slot_capacity(
        container: int, slot: int, index: int = 0, identifier: str | None = None, id: int | None = None
    ) -> dict[str, Any]:
        args = dict(
            action="capacity", container=container, index=index, slot=slot, identifier=identifier, id=id
        )
        return await client.call(_compact(args))

    @app.tool(
        annotations=read,
        description=(
            "返回 PNG、坐标映射和标注目标 ID。agent 标注对象，clean 看实物，rooms 看舱室，wires 看接线，\n"
            "paths 看路径，design 看设计。ids 聚焦已知实体，rect 优先指定游戏坐标范围，annotate 只给指定实体加标注。\n"
            "circuit 用 ids=[电路盒 ID] 查看内部元件、端口和接线。可带 operations 预演，rect 使用盒内坐标。\n"
            "agent 或 design 单选炮塔时显示射界，turretArc.pivot 为转轴游戏坐标，handles 为各手柄的截图像素坐标。\n"
            "lighting=true 显示编辑器灯光预览。lightTime 为闪烁和脉冲取样时间（秒），默认 0。\n"
            "scope 省略时预览当前视图，-1 预览主艇，0 起预览对应关联艇。只有当前视图可预演 operations。\n"
            "key 预览蓝图，module 预览保存的组合，assemblyKey 预览游戏组合。手动 XML 传 assemblyPath，含多个组合时同时传 assemblyKey。预览保留当前文档。\n"
            "palette 用 keys 传 1 至 24 个 prefabs 搜索结果的 key，对照部件实物，无需提前放置。\n"
            "可传入 operations 和当前 session、revision 预览修改并返回变更及新增问题，不写入会话。"
        ),
    )
    async def snapshot(
        mode: SnapshotMode = "agent",
        scope: StrictInt | None = None,
        ids: list[int | str] | None = None,
        pin: str | None = None,
        hypothetical: dict[str, str] | None = None,
        key: str | None = None,
        module: str | None = None,
        assemblyKey: str | None = None,
        assemblyPath: str | None = None,
        token: str | None = None,
        keys: list[str] | None = None,
        rect: list[float] | None = None,
        annotate: list[int] | None = None,
        width: int = 1600,
        height: int = 900,
        grid: bool = True,
        rulers: bool = True,
        transparent: bool = False,
        lighting: bool = False,
        lightTime: float = 0,
        operations: list[dict[str, Any]] | None = None,
        session: str | None = None,
        revision: int | None = None,
    ) -> CallToolResult:
        data = await client.call(
            _compact(
                dict(
                    action="snapshot",
                    mode=mode,
                    scope=scope,
                    ids=ids,
                    pin=pin,
                    hypothetical=hypothetical,
                    key=key,
                    module=module,
                    assemblyKey=assemblyKey,
                    assemblyPath=assemblyPath,
                    token=token,
                    keys=keys,
                    rect=rect,
                    annotate=annotate,
                    grid=grid,
                    rulers=rulers,
                    width=width,
                    height=height,
                    transparent=transparent,
                    lighting=lighting,
                    lightTime=lightTime,
                    operations=operations,
                    session=session,
                    revision=revision,
                )
            )
        )
        return illustrated(data)

    @app.tool(annotations=read, description=(
        "只读分析，支持带 operations 的编辑预演。image=false 只取数据。\n"
        "coverage 默认分析全部实装炮塔，返回有效射界、遮挡物、重叠、盲区位置与炮座清单 mounts。"
        "试装传 hypothetical={\"炮座ID\":\"武器key\"}，可指定多个，返回 comparison。用于比较静态覆盖范围。\n"
        "trace 从设备或某根线向上游查信号、电源、分组和分支，单个设备可加 pin 指定端口。候选路线表示可能的连接。\n"
        "wire 只突出 ids 中的一根线和两端设备。ids 可引用本批操作的 as 别名。带 operations 时须传 session 和 revision。"
    ))
    async def analyze(
        mode: AnalysisMode,
        ids: list[int | str] | None = None,
        pin: str | None = None,
        hypothetical: dict[str, str] | None = None,
        image: bool = True,
        operations: list[dict[str, Any]] | None = None,
        session: str | None = None,
        revision: int | None = None,
        key: str | None = None,
        rect: list[float] | None = None,
        width: int = 1600,
        height: int = 900,
    ) -> CallToolResult:
        return illustrated(await client.call(_compact(dict(
            action="analyze", mode=mode, ids=ids, pin=pin, image=image, hypothetical=hypothetical,
            operations=operations, session=session, revision=revision, key=key,
            rect=rect, width=width, height=height,
        ))))

    @app.tool(annotations=change, description=(
        "读取编辑器偏好和默认值。传 changes 时仅更新指定的项并记住设置，需要当前 session 和 revision。"
        "例如 {\"snapping\":{\"tolerance\":6,\"wires\":true},\"arrange\":{\"basis\":\"gaps\"},\"circuit\":{\"columnGap\":32}}。"
        "设备或元件的属性用 edit 的 set。"
    ))
    async def editor_settings(
        changes: dict[str, dict[str, Any]] | None = None,
        session: str | None = None,
        revision: int | None = None,
    ) -> dict[str, Any]:
        return await client.call(_compact(dict(action="settings",changes=changes,session=session,revision=revision)))

    @app.tool(annotations=change, description=GENERATION)
    async def generate(
        session: str,
        revision: int,
        target: GenerationTarget = "both",
        rect: list[int] | None = None,
        spacing: int = 100,
        exterior: bool = False,
        rebuildPaths: bool = False,
        gaps: bool = True,
        excludeHulls: list[list[int]] | None = None,
        dryRun: bool = True,
        image: bool | None = None,
        mode: GenerationMode | None = None,
    ) -> CallToolResult:
        data = await client.call(
            _compact(
                dict(
                    action="generate",
                    session=session,
                    revision=revision,
                    target=target,
                    rect=rect,
                    spacing=spacing,
                    exterior=exterior,
                    rebuildPaths=rebuildPaths,
                    gaps=gaps,
                    excludeHulls=excludeHulls,
                    dryRun=dryRun,
                    image=image,
                    mode=mode,
                )
            )
        )
        return illustrated(data)

    @app.tool(
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False),
        description=(
            "在桌面编辑器中选中并聚焦实体。ids=[] 配合 rect 可定位区域。lighting 可切换灯光预览。\n"
            "openDevices=true 可打开仪表、库存或接线板，指定两个设备编号即可并排查看。"
        ),
    )
    async def focus(
        session: str,
        revision: int,
        ids: list[int],
        mode: Mode = "agent",
        rect: list[float] | None = None,
        lighting: bool | None = None,
        openDevices: bool = False,
    ) -> dict[str, Any]:
        return await client.call(
            _compact(
                dict(
                    action="focus",
                    session=session,
                    revision=revision,
                    ids=ids,
                    mode=mode,
                    rect=rect,
                    lighting=lighting,
                    openDevices=openDevices,
                )
            )
        )

    @app.tool(
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False),
        description=(
            "用本机 path 读取 PNG、JPEG、WebP 或 BMP，也可用 fromPrefab 从已启用部件提取主贴图。返回 key 和尺寸，不改动蓝图。\n"
            "省略 base 生成独立装饰，使用 {\"op\":\"add\",\"identifier\":\"返回的 key\",\"x\":16,\"y\":64} 放置。\n"
            "base 指定原部件 key 时，用 {\"op\":\"skin\",\"id\":273,\"key\":\"返回的 key\"} 改变单件外观。\n"
            "可通过 name 指定贴图名称。后续请求请使用本次返回的 session、revision。"
        ),
    )
    async def import_texture(
        session: str,
        revision: int,
        path: str | None = None,
        base: str | None = None,
        name: str | None = None,
        fromPrefab: str | None = None,
    ) -> dict[str, Any]:
        if bool(path) == bool(fromPrefab):
            raise ValueError("请用 path 或 fromPrefab 选择一个贴图来源。")
        return await client.call(
            _compact(
                dict(
                    action="texture",
                    path=path,
                    fromPrefab=fromPrefab,
                    session=session,
                    revision=revision,
                    base=base,
                    name=name,
                )
            )
        )

    @app.tool(
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False),
        description=(
            "读取单人或联机战役的当前主艇。path 指向一份 .save，或仅含一份 .save 的文件夹（包括子目录）。\n"
            "省略 destination 仅预览艇名和计划输出名称。desktop 提取 .sub 到桌面，local 创建游戏本地 Mod。\n"
            "提取后返回 path、原始蓝图 reference 和蓝图库 key，不切换当前蓝图，不修改战役存档。"
        ),
    )
    async def extract_submarine(
        path: str, destination: Literal["desktop", "local"] | None = None
    ) -> dict[str, Any]:
        return await client.call(dict(action="extract_submarine", path=path, destination=destination))

    @app.tool(
        annotations=change,
        description=(
            "将选区复制到 SubStudio 的共享剪贴板，替换上次复制内容。保留属性、内部电线、嵌套库存与自定义贴图。\n"
            "外接线编号列在 externalWireIds。复制不改动蓝图或版本。切换目标蓝图后用其 session 和 revision，\n"
            "以 {\"op\":\"paste\",\"clipboard\":\"返回的 clipboard.token\",\"x\":480,\"y\":-160} 预演和提交。"
        ),
    )
    async def copy_selection(session: str, revision: int, ids: list[int]) -> dict[str, Any]:
        return await client.call(dict(action="copy", session=session, revision=revision, ids=ids))

    @app.tool(
        annotations=change,
        description=(
            "list 默认查组合库，source='game' 查游戏物品组合，path 读取本机组合 XML，q 搜索名称、标识符或来源。get 读取详情。\n"
            "游戏组合用 assemblyKey=items[].key，来自文件的组合还要传 path。import 可用 name 另存到组合库。\n"
            "insert 传组合库 name 或游戏 assemblyKey，指定 x,y 放入当前艇。带 token 核实来源。\n"
            "save 传 name 和 ids 保存选区、接线、库存和贴图。save、import、insert 需 session、revision。\n"
            "写入默认预演，dryRun=false 提交。delete 仅删除组合库副本，需要预演返回的 module.token。"
        ),
    )
    async def module(
        action: Literal["save", "list", "get", "insert", "import", "delete"],
        name: str | None = None,
        source: Literal["game"] | None = None,
        q: str | None = None,
        assemblyKey: str | None = None,
        path: str | None = None,
        ids: list[int] | None = None,
        description: str | None = None,
        x: float | None = None,
        y: float | None = None,
        token: str | None = None,
        dryRun: bool = True,
        session: str | None = None,
        revision: int | None = None,
    ) -> dict[str, Any]:
        return await client.call(_compact(dict(
            action=f"module_{action}", name=name, ids=ids, description=description,
            source=source, q=q, assemblyKey=assemblyKey, path=path,
            x=x, y=y, token=token, dryRun=dryRun, session=session, revision=revision,
        )))

    @app.tool(
        annotations=change,
        description=(
            "按顺序执行一批操作。默认 dryRun=true 预演。先用 snapshot 预览，传 dryRun=false 一次提交。\n"
            "operations 支持 add、generate、move、transform、arrange、mirror、arrange_circuit、circuit、set、duplicate、paste、remove、meta、connect、rewire、route、link、contain、stock、skin。\n"
            "电路盒用 op=circuit、id=盒号、action=add/move/connect/disconnect/remove/rename/label/remove_label。元件参数用 set，完整示例见 overview(section='schema').circuitBox。\n"
            "arrange 传 ids、mode=left/right/top/bottom/centerX/centerY/center/distributeX/distributeY，reference=first/last/selection/room/编号，分布可选 basis=gaps/centers 与 spacing。\n"
            "mirror 按 axis=x 或 y 与 position 坐标镜像复制。arrange_circuit 按信号方向整理 ids，可设 columnGap、rowGap、route。\n"
            "set 与 route 可一次传 ids。connect 和 route 可用 via 指定中间折点或 {x:坐标}/{y:坐标} 走线，attrs 设置 Layer、HiddenInGame、SpriteDepth，wireAttrs 设置 UseSpriteDepth、Width。\n"
            "生成舱室和路径点用 {\"op\":\"generate\",\"target\":\"both\"}，参数见 generate 工具。\n"
            "整组选区使用 {\"op\":\"transform\",\"ids\":[154,274],\"rotation\":15,\"scale\":1.2}。\n"
            "rotation 为顺时针增量角，scale 为相对倍率，可只传一项。仅改炮塔射界时使用 set。\n"
            "paste 使用 copy_selection 的 clipboard.token，x、y 为目标中心，省略时保留原坐标。result.pasted 是主对象的新 ID。\n"
            "改接现有电线一端用 {\"op\":\"rewire\",\"id\":557,\"from\":[240,\"power\"],\"to\":[252,\"power\"]}，保留 ID 和折点。\n"
            "炮塔射界示例 {\"op\":\"set\",\"id\":4,\"component\":\"Turret\",\"attrs\":{\"RotationLimits\":[315,405]}}。\n"
            "从正右方顺时针计角。起止角可以为负或超过 360°，终点减起点需在 0° 至 360° 之间。\n"
            "contain 移动现有物品。新建一叠先查 slot_capacity，再传 {\"op\":\"stock\",\"container\":71,\"slot\":0,\"identifier\":\"steel\",\"count\":4}。\n"
            "Hull 表示舱室。外观操作 skin 的 key 使用 import_texture 的结果，key=null 恢复单件原外观。\n"
            "示例 [{\"op\":\"add\",\"identifier\":\"pump\",\"x\":16,\"y\":64,\"as\":\"p\"},\n"
            "{\"op\":\"set\",\"id\":\"p\",\"component\":\"Pump\",\"attrs\":{\"MaxFlow\":150}}]。\n"
            "返回新建、修改、删除的 ID、别名和新增问题。impact=true 附连带变化、依赖与诊断差异，不模拟游戏。提交后可整批撤销，不自动保存。"
        ),
    )
    async def edit(
        session: str, revision: int, operations: list[dict[str, Any]], dryRun: bool = True, label: str = "",
        impact: bool = False,
    ) -> dict[str, Any]:
        return await client.call(
            dict(
                action="edit",
                session=session,
                revision=revision,
                operations=operations,
                dryRun=dryRun,
                label=label,
                impact=impact,
            )
        )

    @app.tool(
        annotations=change,
        description=(
            "默认读取主蓝图的保存选项。修改主艇时只传变动字段和 session、revision，默认预演，dryRun=false 提交并支持撤销。\n"
            "scope 从 0 起读取关联艇设置。修改关联艇的保存选项时请将字段与 scope 一起交给 document(save/export/publish)。\n"
            "潜艇或穿梭艇传 ship，如 {price:25000,ismanuallyoutfitted:true}。minPrice 和 factions 只读。\n"
            "站点模块传 harbor。enabled 开启港口建设，category 分类，price 建造价格，timeStepsToBuild 工作班次，"
            "materials 为 [{item:'steel',amount:5}]，requiredResearch 为单项科技 ID 或空串，"
            "maxCountPerCategory 是同类上限或 null。返回分类、科技、外接方向和问题。材料可用 search 查 prefabs。\n"
            "document(save) 保存项目，document(publish) 导出可购买模块。"
        ),
    )
    async def save_options(
        scope: StrictInt | None = None,
        ship: dict[str, Any] | None = None,
        harbor: dict[str, Any] | None = None,
        description: str | None = None,
        session: str | None = None,
        revision: int | None = None,
        dryRun: bool = True,
    ) -> dict[str, Any]:
        return await client.call(_compact(dict(
            action="save_options", scope=scope, ship=ship, harbor=harbor, description=description,
            session=session, revision=revision, dryRun=dryRun,
        )))

    @app.tool(
        annotations=change,
        description=(
            "open 用蓝图库 key 打开，new 用 name、kind 创建，import 从本机 path 读取 .sub。\n"
            "close 关闭当前蓝图。仅 discard=true 才丢弃未保存内容。action=scope 切换编辑目标，-1 为主艇，0 起对应 linked 数组。\n"
            "undo/redo 撤销或重做，reload 刷新 Mod。save、export、publish 省略 scope 或传 -1 保存整艇，scope>=0 仅输出对应关联艇。\n"
            "replace_linked 指定 scope 和来源（蓝图库 key 或 .sub 路径 path），port 可指定新艇对接口 ID。默认预演，核对后用原参数、token 和 dryRun=false 提交。\n"
            "save 保存项目与 Skins。export 按 path 导出 .sub 或 .zip，依赖自定义贴图时请选择 .zip。\n"
            "save、publish、export 可直接附带 save_options 中的 ship 或 harbor 改动。"
            "publish 将蓝图、贴图及已启用的港口建设配置写入游戏 LocalMods，港口建设也可导出完整 .zip。\n"
            "update=true 先返回同名包的路径、文件和备份位置，不写入。用户明确确认后用原参数和返回的 confirmation 再次提交。"
        ),
    )
    async def document(
        action: Literal[
            "open", "new", "import", "scope", "replace_linked", "save", "export", "publish", "undo", "redo", "reload", "close"
        ],
        session: str,
        revision: int,
        key: str | None = None,
        name: str | None = None,
        kind: Kind | None = None,
        scope: StrictInt | None = None,
        path: str | None = None,
        port: StrictInt | None = None,
        token: str | None = None,
        dryRun: StrictBool | None = None,
        discard: bool = False,
        update: bool = False,
        confirmation: str | None = None,
        ship: dict[str, Any] | None = None,
        harbor: dict[str, Any] | None = None,
        description: str | None = None,
    ) -> dict[str, Any]:
        configured = ship is not None or harbor is not None or description is not None
        if configured and action not in ("save", "publish", "export"):
            raise ValueError("请在保存或导出时提供设置。")
        if action != "replace_linked" and (port is not None or token is not None or dryRun is not None):
            raise ValueError("port、token 和 dryRun 仅用于 replace_linked。")
        return await client.call(
            _compact(
                dict(
                    action=action,
                    session=session,
                    revision=revision,
                    key=key,
                    name=name,
                    kind=kind,
                    scope=scope,
                    path=path,
                    port=port,
                    token=token,
                    dryRun=dryRun,
                    discard=discard,
                    update=update,
                    confirmation=confirmation,
                    ship=ship,
                    harbor=harbor,
                    description=description,
                )
            )
        )

    return app


def _json_request(values):
    if not values or values == ["-"]:
        return json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
    if values[0].startswith("@"):
        return json.loads(Path(values[0][1:]).read_text(encoding="utf-8-sig"))
    source = " ".join(values)
    try:
        return json.loads(source)
    except json.JSONDecodeError:
        if os.name != "nt" or not source.startswith("{"):
            raise
        import ctypes

        get_args = ctypes.windll.kernel32.GetCommandLineW
        get_args.restype = ctypes.c_wchar_p
        raw = get_args()
        return json.loads(raw[raw.index("{") : raw.rindex("}") + 1])


def parser():
    result = argparse.ArgumentParser(
        prog="Agent.cmd",
        description="SubStudio · 与桌面程序共用编辑会话的命令行工具",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=r"""
建议先查看蓝图，再预演并提交。示例可在 PowerShell 7 运行。
  .\Agent.cmd survey
  .\Agent.cmd survey --room 压载舱 --side right --system pumps --out pump.png
  .\Agent.cmd survey --ids 274 --details
  .\Agent.cmd survey --system weapons --no-details
  $s = .\Agent.cmd status | ConvertFrom-Json
  .\Agent.cmd generate --session $s.session --revision $s.revision --out layout.png
  .\Agent.cmd snapshot --ids 4 --mode agent --out turret.png
  .\Agent.cmd overview
  .\Agent.cmd snapshot --out full.png --mode agent
  .\Agent.cmd snapshot --out parts.png --mode palette --keys reactor1 junctionbox pump
  $ships = .\Agent.cmd call '{"action":"library","kind":"Shuttle","source":"vanilla"}' | ConvertFrom-Json
  .\Agent.cmd snapshot --mode clean --key $ships.items[0].key --out shuttle.png
  .\Agent.cmd snapshot --mode clean --scope 0 --out linked.png
  .\Agent.cmd call '{"action":"find","q":"水泵","limit":5}'
  .\Agent.cmd call '{"action":"extract_submarine","path":"战役.save"}'
  .\Agent.cmd snapshot --out detail.png --mode wires --ids 154
  .\Agent.cmd call '{"action":"inspect","ids":[154],"depth":1}'
  .\Agent.cmd schema
  Get-Content -Raw .\request.json | .\Agent.cmd call
  .\Agent.cmd call '@preview.json' --out preview.png

本机服务的 /?agent=1 提供可直接操作的标注画布。导入贴图用 texture，
新增装饰用 add，单件外观用 skin。带自定义贴图的蓝图请导出 .zip。
提取主艇时，省略 destination 仅预览，desktop 导出至桌面，local 创建本地 Mod。
修改或预演当前蓝图必须提供 overview 的 session、revision。edit 默认 dryRun=true，
显式传 dryRun=false 才提交。复杂 JSON 建议通过文件或标准输入传递。""",
    )
    commands = result.add_subparsers(dest="command")
    for name, help_text in [
        ("overview", "当前蓝图、舱室、会话和版本"),
        ("status", "精简会话状态"),
        ("diagnose", "检查问题"),
        ("settings", "查看吸附、排列与电路整理设置"),
        ("schema", "操作格式及 JSON 示例"),
        ("mcp", "启动 MCP stdio 服务"),
    ]:
        commands.add_parser(name, help=help_text)
    modules = commands.add_parser("module", help="查看、导入或插入游戏和组合库中的物品组合")
    modules.add_argument("operation", choices=("list", "get", "import", "insert", "save", "delete"))
    modules.add_argument("--source", choices=["game"], help="仅查看游戏组合")
    modules.add_argument("--q", help="名称、标识符或来源")
    modules.add_argument("--path", help="游戏物品组合 XML 文件")
    modules.add_argument("--assembly-key", dest="assemblyKey")
    modules.add_argument("--name")
    modules.add_argument("--ids", nargs="+", type=int)
    modules.add_argument("--x", type=float)
    modules.add_argument("--y", type=float)
    modules.add_argument("--token")
    modules.add_argument("--session")
    modules.add_argument("--revision", type=int)
    modules.add_argument("--commit", action="store_false", dest="dryRun")
    survey = commands.add_parser(
        "survey", help="查看舱室、设备参数、供电、控制接线和库存；用 --out 同时生成位置图"
    )
    survey.add_argument("--q", help="名称、标签、组件、#编号")
    survey.add_argument("--ids", nargs="+", type=int)
    survey.add_argument("--room", help="舱室名或 ID")
    survey.add_argument("--side", choices=["left", "right", "top", "bottom"])
    survey.add_argument("--system", choices=System.__args__)
    survey.add_argument("--kind", help="对象类型，如 Hull、Item、Structure、Gap、Wire")
    survey.add_argument("--contained", action=argparse.BooleanOptionalAction, default=None)
    survey.add_argument("--details", action=argparse.BooleanOptionalAction, default=None)
    survey.add_argument("--rect", nargs=4, type=float, metavar=("X", "Y", "W", "H"))
    survey.add_argument("--limit", type=int, default=12)
    survey.add_argument("--offset", type=int, default=0)
    survey.add_argument("--out", metavar="FILE.png")
    generate = commands.add_parser(
        "generate",
        help="预演补全舱室和路径点，用 --commit 提交",
        description="先用 status 或 survey 获取 session 和 revision。默认预演全图，检查结果后用相同参数加 --commit 提交。",
    )
    generate.add_argument("--session", required=True)
    generate.add_argument("--revision", type=int, required=True)
    generate.add_argument(
        "--target", choices=GenerationTarget.__args__, default="both",
        help="hulls 补全舱室，waypoints 补全路径点，默认两者同时生成",
    )
    generate.add_argument("--rect", nargs=4, type=int, metavar=("X", "Y", "W", "H"), help="按左上角和宽高限定范围")
    generate.add_argument(
        "--exclude-hull", nargs=4, type=int, dest="excludeHulls", action="append",
        metavar=("X", "Y", "W", "H"), help="排除预览中的一个舱室，可多次指定",
    )
    generate.add_argument("--spacing", type=int, default=100, help="路径点间距，60 至 200，默认 100")
    generate.add_argument("--exterior", action="store_true", help="生成艇外路径，仅限全图")
    generate.add_argument("--rebuild-paths", dest="rebuildPaths", action="store_true", help="重建普通路径点")
    generate.add_argument("--no-gaps", dest="gaps", action="store_false", help="跳过门和平台的间隙")
    generate.add_argument("--mode", choices=GenerationMode.__args__, help="选择预览视图")
    generate.add_argument("--out", metavar="FILE.png", help="保存生成预览图")
    generate.add_argument("--commit", dest="dryRun", action="store_false", help="提交修改，可整批撤销")
    analysis = commands.add_parser("analyze", help="射界分析、追踪来源或单线查看")
    analysis.add_argument("mode",choices=("coverage","trace","wire"))
    analysis.add_argument("--ids",nargs="+",type=int)
    analysis.add_argument("--pin",help="追踪设备指定端口")
    analysis.add_argument("--mount",nargs=2,action="append",metavar=("ID","KEY"),help="在预留炮座上试装，可重复")
    analysis.add_argument("--out",metavar="FILE.png",help="同时输出分析图")
    analysis.add_argument("--key",help="预览指定蓝图，不切换文档")
    analysis.add_argument("--session")
    analysis.add_argument("--revision",type=int)
    shot = commands.add_parser("snapshot", help="渲染 PNG 并输出像素坐标和游戏坐标的对应关系")
    shot.add_argument("--out", required=True, metavar="FILE.png")
    shot.add_argument(
        "--mode", choices=MODES, default="agent", help="，".join(k + " " + v for k, v in MODES.items())
    )
    shot.add_argument("--pin",help="追踪指定端口")
    shot.add_argument("--mount",nargs=2,action="append",metavar=("ID","KEY"),help="在预留炮座上试装，可重复")
    shot.add_argument("--ids", nargs="+", type=int, help="聚焦指定实体")
    shot.add_argument("--key", help="查看指定蓝图库项目，不切换当前文档")
    shot.add_argument("--scope", type=int, help="默认当前视图，-1 为主艇，0 起为关联艇")
    shot.add_argument("--module", help="按名称预览组合")
    shot.add_argument("--assembly-key", dest="assemblyKey", help="游戏物品组合的 key")
    shot.add_argument("--assembly-path", dest="assemblyPath", help="游戏物品组合 XML 路径")
    shot.add_argument("--token", help="核对组合是否改变")
    shot.add_argument("--keys", nargs="+", help="palette 视图展示的部件 key，1 到 24 个")
    shot.add_argument("--annotate", nargs="+", type=int, help="限定标注的实体 ID")
    shot.add_argument(
        "--rect", nargs=4, type=float, metavar=("X", "Y", "W", "H"), help="游戏坐标，按左上角和宽高指定"
    )
    shot.add_argument("--width", type=int, default=1600)
    shot.add_argument("--height", type=int, default=900)
    shot.add_argument("--transparent", action="store_true")
    shot.add_argument("--lighting", action="store_true", help="显示灯光预览")
    shot.add_argument("--light-time", type=float, dest="lightTime", default=0, help="预览时刻（秒）")
    shot.add_argument("--no-grid", dest="grid", action="store_false")
    shot.add_argument("--no-rulers", dest="rulers", action="store_false")
    call = commands.add_parser("call", help="传入 JSON 请求、@文件路径或标准输入")
    call.add_argument("json", nargs="*")
    call.add_argument("--out", help="截图的 PNG 路径，或 export 的 .sub、.zip 路径")
    return result


async def cli(options):
    action, out = options.pop("command"), options.pop("out", None)
    if action == "module":
        action = "module_" + options.pop("operation")
    data = _json_request(options["json"]) if action == "call" else _compact(dict(action=action, **options))
    if not isinstance(data, dict):
        raise ValueError("请求必须是 JSON 对象。")
    if action in ("analyze","snapshot") and (mounts:=data.pop("mount",None)):
        data["hypothetical"] = dict(mounts)
    if "out" in data:
        if out is not None and data["out"] != out:
            raise ValueError("请求中的 out 与 --out 路径不一致。")
        out = data.pop("out")
    if out is not None:
        if data.get("action") not in ("snapshot", "export", "survey", "generate", "analyze", "selection"):
            raise ValueError("--out 用于 survey、selection、generate、analyze、snapshot 和 export。")
        data["path"] = out
    picture = data.get("action") in ("survey", "generate", "analyze", "selection")
    if picture:
        data["image"] = bool(data.get("path"))
    if data.get("action") == "snapshot" or picture and data["image"]:
        if not data.get("path"):
            raise ValueError("截图需要输出路径。请添加 --out view.png 或在请求里传入 out 字段。")
        target = _file(data.pop("path"), ".png")
    result = await Client().call(data)
    if "png" in result:
        try:
            atomic_save(target, base64.b64decode(result.pop("png")), replace=True)
        except OSError as error:
            if not result.get("result", {}).get("committed"):
                raise
            result["imageError"] = f"修改已提交，预览图写入失败。{error}"
        else:
            result["path"] = str(target)
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(",", ":")))


def main():
    commands = parser()
    args = commands.parse_args()
    if not args.command:
        commands.print_help()
        return
    if args.command == "schema":
        print(json.dumps(schema(), ensure_ascii=False, indent=2))
        return
    if args.command == "mcp":
        mcp_server().run(transport="stdio")
    else:
        asyncio.run(cli(vars(args)))


if __name__ == "__main__":
    try:
        main()
    except (
        ValueError,
        RuntimeError,
        OSError,
        http.client.HTTPException,
    ) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        sys.exit(1)
