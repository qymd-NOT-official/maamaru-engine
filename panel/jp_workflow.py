"""日服工作流沿用日服任务的参数定义、执行器和回本丸检查。"""
import uuid

from touken import jp_daily
from touken.flow_control import FlowAborted
from touken.flows.report_judge import _practice_report_status


def valid_field(field, value):
    kind = field["type"]
    if kind == "toggle":
        return type(value) is bool
    if kind == "select":
        return isinstance(value, str) and bool(value) and any(
            value == option[0] for option in field["options"])
    if kind == "number":
        return (type(value) is int and value >= field.get("min", 0)
                and ("max" not in field or value <= field["max"]))
    return kind == "text" and isinstance(value, str) and (field.get("default") == "" or bool(value.strip()))


def available(script, scripts):
    return (isinstance(script, str) and script.startswith("jp-")
            and script not in ("jp-workflow", "jp-daily") and script in scripts)


def catalog(scripts):
    for key, info in scripts.items():
        if not available(key, scripts):
            continue
        category = "chore"
        if key in ("jp-practice", "jp-sortie", "jp-sakura", "jp-pumpkin", "jp-edocastle"):
            category = "battle"
        elif key == "jp-formation-preset":
            category = "cold"
        yield {**info, "type": key, "category": category,
               "params": [{**f, "default": 0} if f["key"] == "max_skips" else f for f in info["params"]]}


def legacy_presets(settings):
    steps = settings.get("params", {}).get("jp-workflow", {}).get("nodes")
    if not isinstance(steps, list) or not steps:
        return []
    nodes = []
    for step in steps:
        step = step if isinstance(step, dict) else {}
        valid = isinstance(step.get("script"), str) and isinstance(step.get("params", {}), dict)
        nodes.append({"type": step["script"] if valid else "不可用的任务",
                      "params": step.get("params", {}) if valid else {}})
    return [{"id": "jp-legacy", "name": "日服自定义工作流", "nodes": nodes, "after": "none"}]


def execution(preset):
    return {"nodes": [{"script": n["type"], "params": n.get("params", {})} for n in preset["nodes"]],
            "workflow_id": preset["id"], "workflow_name": preset["name"]}


def make_preset(body, scripts, preset_id=None):
    from .workflow import MAX_NODES, WorkflowError
    if not isinstance(body, dict) or not isinstance(body.get("name"), str) or not 1 <= len(body["name"].strip()) <= 30:
        raise WorkflowError("流程名称请填写 1 到 30 个字")
    if body.get("after", "none") != "none" or body.get("daily_mode"):
        raise WorkflowError("日服流程结束后留在本丸")
    nodes = body.get("nodes")
    if not isinstance(nodes, list) or not 1 <= len(nodes) <= MAX_NODES:
        raise WorkflowError(f"请添加 1 到 {MAX_NODES} 块积木")
    if any(not isinstance(n, dict) or not available(n.get("type"), scripts) for n in nodes):
        raise WorkflowError("流程里有不可用的日服任务")
    preset = {"id": preset_id or uuid.uuid4().hex[:8], "name": body["name"].strip(), "after": "none",
              "nodes": [{"type": n["type"], "params": n.get("params", {})} for n in nodes]}
    try:
        plan(execution(preset), scripts)
    except FlowAborted as exc:
        raise WorkflowError(str(exc)) from exc
    return preset


def plan(params, scripts):
    """在第一步前检查全部节点。预设内容有变化时，执行器仍会在换人前复核。"""
    nodes = params.get("nodes") if isinstance(params, dict) else None
    if not isinstance(nodes, list) or not nodes:
        raise FlowAborted("请先添加日服工作流步骤")
    steps = []
    for number, node in enumerate(nodes, 1):
        script = node.get("script") if isinstance(node, dict) else None
        if not available(script, scripts):
            raise FlowAborted(f"第{number}步不是可用的日服任务")
        info = scripts[script]
        fields = {field["key"]: field for field in info["params"]}
        saved = node.get("params", {})
        if not isinstance(saved, dict) or saved.keys() - fields.keys():
            raise FlowAborted(f"第{number}步参数已变化，请检查后重新保存")
        settings = {}
        for key, field in fields.items():
            default = 0 if key == "max_skips" else field["default"]
            value = saved.get(key, default)
            if not valid_field(field, value):
                raise FlowAborted(f"第{number}步「{info['label']}」的{field['label']}无效，请重新设置")
            settings[key] = value
        steps.append((script, info["label"], settings))
    return steps


def run(steps, config_path, registry):
    from .formation_workflow import reservations
    try:
        reserved = reservations([(s, p) for s, _, p in steps], registry, jp=True)
    except ValueError as exc:
        raise FlowAborted(str(exc)) from exc
    for number, (script, label, settings) in enumerate(steps, 1):
        if number - 1 in reserved:
            settings = {**settings, "_reserved": reserved[number - 1]}
        step = f"第{number}/{len(steps)}步 {label}"
        yield f"[日服工作流] {step}"
        try:
            if number == 1:
                jp_daily._home(startup=True, collecting=script == "jp-expedition-collect")
            for line in registry[script]["fn"](config_path, settings):
                yield line
                if script == "jp-practice" and isinstance(line, str):
                    status = _practice_report_status(line)
                    if line == "[演练] 到达演练失败" or (status and status.startswith("✗")):
                        raise FlowAborted(status or line)
            collect_next = number < len(steps) and steps[number][0] == "jp-expedition-collect"
            jp_daily._home(collecting=collect_next)
        except (FlowAborted, jp_daily.jp_sally.SallyStop, jp_daily.jp_browser.BrowserError,
                jp_daily.jp_vision.TemplateNotFound, TimeoutError, ValueError) as exc:
            raise FlowAborted(f"{step}未完成，工作流已停止。{exc}") from exc
        yield f"[日服工作流] {step}已完成，已回本丸"
