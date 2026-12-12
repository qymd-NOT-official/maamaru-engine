"""日服工作流沿用日服任务的参数定义、执行器和回本丸检查。"""
from touken import jp_daily
from touken.flow_control import FlowAborted
from touken.flows.report_judge import _practice_report_status


def _valid(field, value):
    kind = field["type"]
    if kind == "toggle":
        return type(value) is bool
    if kind == "select":
        return isinstance(value, str) and bool(value) and any(
            value == option[0] for option in field["options"])
    if kind == "number":
        return (type(value) is int and value >= field.get("min", 0)
                and ("max" not in field or value <= field["max"]))
    return kind == "text" and isinstance(value, str) and bool(value.strip())


def plan(params, scripts):
    """在第一步前检查全部节点。预设内容有变化时，执行器仍会在换人前复核。"""
    nodes = params.get("nodes") if isinstance(params, dict) else None
    if not isinstance(nodes, list) or not nodes:
        raise FlowAborted("请先添加日服工作流步骤")
    steps = []
    for number, node in enumerate(nodes, 1):
        script = node.get("script") if isinstance(node, dict) else None
        if (not isinstance(script, str) or not script.startswith("jp-")
                or script in ("jp-workflow", "jp-daily") or script not in scripts):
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
            if not _valid(field, value):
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
                jp_daily._home(startup=True)
            for line in registry[script]["fn"](config_path, settings):
                yield line
                if script == "jp-practice" and isinstance(line, str):
                    status = _practice_report_status(line)
                    if line == "[演练] 到达演练失败" or (status and status.startswith("✗")):
                        raise FlowAborted(status or line)
            jp_daily._home()
        except (FlowAborted, jp_daily.jp_sally.SallyStop, jp_daily.jp_browser.BrowserError,
                jp_daily.jp_vision.TemplateNotFound, TimeoutError, ValueError) as exc:
            raise FlowAborted(f"{step}未完成，工作流已停止。{exc}") from exc
        yield f"[日服工作流] {step}已完成，已回本丸"
