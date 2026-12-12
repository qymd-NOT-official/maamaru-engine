# -*- coding: utf-8 -*-
"""日服游戏页的常驻画面读取与输入通道。

与 jp_click_probe（标定后点一次的诊断）不同，这里供自动化任务长期持有：
页面级连接常驻，每次取帧和点击前都核对窗口尺寸——尺寸变了立即熔断，
绝不盲点。重连策略由调用方（出阵状态机）决定，本层保持简单可测。
"""
from __future__ import annotations

import base64
import io
import time
from urllib.parse import urlsplit

from . import jp_browser_probe as frames
from . import jp_listener


class BrowserError(RuntimeError):
    """游戏页连接/画面异常；文案面向玩家，不含连接细节。"""


_WASM_FAILURES = {
    'ERR_CONTENT_LENGTH_MISMATCH': '文件长度不符',
    'ERR_CONNECTION_CLOSED': '连接提前关闭',
    'ERR_CONNECTION_RESET': '连接被重置',
    'ERR_TIMED_OUT': '连接超时',
}


def _wasm_download_failure(events, since):
    attempts = {}
    for event in events:
        if event.get('method') != 'Log.entryAdded':
            continue
        entry = event.get('params', {}).get('entry', {})
        timestamp = entry.get('timestamp')
        if not isinstance(timestamp, (int, float)) or timestamp < since:
            continue
        url = urlsplit(entry.get('url') or '')
        if (entry.get('source') != 'network' or entry.get('level') != 'error'
                or url.scheme != 'https' or url.hostname != 'static.touken-ranbu.jp'
                or not url.path.startswith('/webgl/')
                or url.path.rsplit('/', 1)[-1] not in ('touken.wasm', 'touken.wasm.gz')):
            continue
        code = str(entry.get('text', '')).rsplit('net::', 1)[-1].strip()
        if code in _WASM_FAILURES:
            attempts.setdefault(url.path, {})[timestamp] = code
    for failures in attempts.values():
        recent = sorted(failures.items())[-2:]
        if len(recent) == 2 and recent[1][0] - recent[0][0] <= 60000:
            return '、'.join(dict.fromkeys(_WASM_FAILURES[code] for _, code in recent))
    return None


_KICK_EXPRESSION = """\
(function () {
    try {
        if (typeof main !== 'undefined' && main && typeof main.init === 'function') {
            main.init();
            return 'kicked';
        }
        return 'no-main';
    } catch (e) {
        return 'error';
    }
})()
"""


class JpBrowser:
    """一个日服游戏页的操作通道；恰好一个游戏页才允许连接。"""

    def __init__(self):
        self._socket: jp_listener._CdpSocket | None = None
        self._page_id: str | None = None
        self._view: dict | None = None
        self._enforce_view = True
        self._reload_started_at = 0.0

    # ---- 生命周期 ----

    def connect(self) -> "JpBrowser":
        self.close()
        rows = jp_listener._http_json('/json/list') or []
        pages = [row for row in rows if frames.is_game_page(row)]
        if not pages:
            raise BrowserError('未找到日服游戏页面，请从まあ丸打开游戏并进入本丸')
        if len(pages) != 1:
            raise BrowserError('请只保留一个日服游戏页面')
        page = pages[0]
        socket = jp_listener._CdpSocket(page['webSocketDebuggerUrl'])
        self._socket, self._page_id = socket, page['id']
        try:
            self._view = self._read_view()
        except Exception:
            self.close()
            raise
        return self

    def close(self) -> None:
        socket, self._socket = self._socket, None
        if socket:
            socket.close()

    def __enter__(self) -> "JpBrowser":
        return self.connect()

    def __exit__(self, *exc) -> None:
        self.close()

    @property
    def page_id(self) -> str | None:
        return self._page_id

    @property
    def base_view(self) -> dict | None:
        return dict(self._view) if self._view else None

    # ---- 底层调用 ----

    def _call(self, method: str, params: dict | None = None,
              timeout: float = 5.0) -> dict:
        if self._socket is None:
            raise BrowserError('尚未连接游戏页面')
        try:
            return self._socket.call(method, params, timeout=timeout)
        except ConnectionError:
            self.close()
            raise BrowserError('与游戏页面的连接已断开，请确认浏览器仍在运行')

    def _read_view(self) -> dict:
        view = self._call('Page.getLayoutMetrics')['cssLayoutViewport']
        if view.get('clientWidth', 0) <= 0 or view.get('clientHeight', 0) <= 0:
            raise BrowserError('游戏画面尺寸无效，请恢复游戏窗口后重试')
        return view

    def check_view(self) -> dict:
        """核对窗口尺寸与连接时一致；变了立即熔断，绝不盲点。"""
        current = self._read_view()
        base = self._view or current
        if self._enforce_view and (current['clientWidth'], current['clientHeight']) != (
                base['clientWidth'], base['clientHeight']):
            raise BrowserError('游戏窗口尺寸已变化，已停止操作；请恢复窗口后重新开始')
        return current

    def relaxed_view(self):
        """暂时关闭视口尺寸熔断（上下文管理器）。

        仅用于刷新后的启动序列：页面导航期间滚动条显隐会让视口读数
        抖动一个滚动条宽度，而启动按钮全按模板命中的归一化坐标点击，
        不受这点抖动影响。退出时以当前读数重锁基线，恢复熔断。"""
        import contextlib

        @contextlib.contextmanager
        def _relaxed():
            self._enforce_view = False
            try:
                yield
            finally:
                self._enforce_view = True
                try:
                    self._view = self._read_view()
                except BrowserError:
                    pass  # 页面还在导航就保持旧基线；下次 check_view 会兜底

        return _relaxed()

    def _send(self, method: str, params: dict | None = None) -> None:
        """只发不等应答（ack 进 backlog，后续 _call 会自动收掉）。

        输入通道专用：游戏嵌在跨源 iframe 里，熄屏/后台时 dispatch 的应答
        会被浏览器压到 5 秒后才回，但事件本身即刻送达——等 ack 纯属自残。
        """
        if self._socket is None:
            raise BrowserError('尚未连接游戏页面')
        try:
            self._socket.send(method, params or {})
        except ConnectionError:
            self.close()
            raise BrowserError('与游戏页面的连接已断开，请确认浏览器仍在运行')

    def reload(self, settle_timeout: float = 20.0) -> None:
        """刷新游戏页（相当于 F5）。仅用于长时间黑屏加载的自愈。

        刷新后页面 target 不变，socket 连接仍然有效；浏览器崩溃导致的
        连接断开按 BrowserError 抛出，由状态机安全停止。
        刷新完成后重新锁存视口基线：页面导航期间滚动条显隐会让
        getLayoutMetrics 抖动，而窗口本身并没有动——这不算「用户改了窗口」。"""
        self._reload_started_at = time.time() * 1000
        self._call('Page.reload', {'ignoreCache': False}, timeout=5)
        self._view = self._wait_view_stable(timeout=settle_timeout)

    def startup_download_failure(self) -> str | None:
        """读游戏框内的错误记录，保留网页上的报错弹窗及启动现场。"""
        from websocket import WebSocketException

        rows = jp_listener._http_json('/json/list') or []
        game_frames = []
        for row in rows:
            target = urlsplit(row.get('url', ''))
            if (row.get('type') == 'iframe' and target.scheme == 'https'
                    and target.hostname == 'www.touken-ranbu.jp'
                    and target.path.startswith('/webgl/')):
                game_frames.append(row)
        # 跨站游戏框可能单独列出，也可能由 DMM 标签页承载。
        target = (game_frames[0] if len(game_frames) == 1 else
                  next((row for row in rows if row.get('id') == self._page_id), None))
        if not target or not target.get('webSocketDebuggerUrl'):
            return None
        socket = None
        try:
            socket = jp_listener._CdpSocket(target['webSocketDebuggerUrl'])
            socket.call('Log.enable', timeout=2)
            socket.call('Log.disable', timeout=2)
        except (OSError, RuntimeError, TimeoutError, WebSocketException):
            pass  # 错误记录不可用时，交回原有启动判断
        finally:
            if socket:
                socket.close()
        return _wasm_download_failure(socket.backlog, self._reload_started_at) if socket else None

    def close_dmm_campaign_banner(self) -> bool:
        """关闭挡住游戏右下角的 DMM 活动浮窗。"""
        result = self._call('Runtime.evaluate', {
            'expression': """(() => {
                if (!['play.games.dmm.com', 'pc-play.games.dmm.com'].includes(location.hostname)) return false;
                const buttons = document.querySelectorAll(
                    'button[aria-label="close"][data-gtm-action-detail="switch_cp-banner-close"]');
                if (buttons.length !== 1 || !buttons[0].getClientRects().length) return false;
                buttons[0].click();
                return true;
            })()""",
            'returnByValue': True,
        }, timeout=5)
        return result.get('result', {}).get('value') is True

    def _wait_view_stable(self, timeout: float = 20.0) -> dict:
        """刷新后等视口尺寸读数稳定下来再锁存基线。

        页面导航期间滚动条显隐会让 getLayoutMetrics 抖动；连续两次读到
        同样的尺寸才算稳。超时仍不稳按异常抛，状态机会安全停止。"""
        deadline = time.monotonic() + timeout
        last = None
        while time.monotonic() < deadline:
            try:
                view = self._read_view()
            except (BrowserError, TimeoutError):
                # 页面加载主线程忙时 CDP 应答会超时（慢链路实测常态），
                # 与「读数失败」同等对待：等它，别炸。
                view = None
            if view and view == last:
                return view
            last = view
            time.sleep(0.5)
        raise BrowserError('刷新后游戏画面尺寸一直不稳定，已停止；请人工查看浏览器')

    def kick_startup(self) -> bool:
        """游戏没起来时在 gadget 框架里补踹一脚启动链（main.init）。

        刷新后 DMM 侧偶尔只加载了外壳、游戏初始化没被调用，画面永远停在
        白页。本方法不动鼠标键盘，纯协议层调用：
        返回 True = 游戏已在跑，或已成功补踹（随后会自己走音量注意→标题页）；
        返回 False = gadget 框架缺失或加载失败（死壳），踹无可踹，
        只能刷新页面重骰。"""
        tree = self._call('Page.getFrameTree', timeout=8)['frameTree']
        gadget_id = None
        game_up = False
        stack = [tree]
        while stack:
            node = stack.pop()
            url = urlsplit(node['frame'].get('url', ''))
            # 游戏本体跑在 gadget 里的 webgl 子框架；它已经在了就是活着。
            # 加载失败的框架 url 是 chrome-error://，不会匹配这两个特征，
            # 自然落到「找不到 → False」；其余无关框架（统计挂件等）忽略。
            if url.hostname == 'www.touken-ranbu.jp' and url.path.startswith('/webgl/'):
                game_up = True
            elif (url.hostname in ('osapi.dmm.com', 'osapi.games.dmm.com')
                  and url.path.startswith('/gadgets/')):
                gadget_id = node['frame']['id']
            stack.extend(node.get('childFrames') or [])
        if game_up:
            return True
        if gadget_id is None:
            return False
        world = self._call('Page.createIsolatedWorld',
                           {'frameId': gadget_id}, timeout=8)
        result = self._call('Runtime.evaluate', {
            'expression': _KICK_EXPRESSION,
            'contextId': world['executionContextId'],
            'returnByValue': True,
        }, timeout=10)
        value = (result.get('result') or {}).get('value')
        return value == 'kicked'

    # ---- 画面与输入 ----

    def screenshot(self):
        """取一帧游戏画面（PIL RGB 图）；取帧前先核对窗口尺寸。"""
        self.check_view()
        encoded = self._call('Page.captureScreenshot',
                             {'format': 'png', 'fromSurface': True}, timeout=12)['data']
        from PIL import Image
        raw = base64.b64decode(encoded, validate=True)
        with Image.open(io.BytesIO(raw)) as picture:
            picture.load()
            return picture.convert('RGB')

    def click(self, nx: float, ny: float, settle: float = 0.1) -> None:
        """按画面归一化坐标点击一次（移动-按下-松开完整序列，只发不等应答）。"""
        if (isinstance(nx, bool) or isinstance(ny, bool)
                or not isinstance(nx, (int, float)) or not isinstance(ny, (int, float))
                or not (0 < nx < 1 and 0 < ny < 1)):
            raise ValueError('点击位置必须在游戏画面内')
        view = self.check_view()
        point = {'x': nx * view['clientWidth'], 'y': ny * view['clientHeight'],
                 'button': 'left', 'clickCount': 1}
        self._send('Input.dispatchMouseEvent',
                   {**point, 'type': 'mouseMoved', 'button': 'none', 'buttons': 0})
        time.sleep(settle)
        error = None
        try:
            self._send('Input.dispatchMouseEvent',
                       {**point, 'type': 'mousePressed', 'buttons': 1})
            time.sleep(settle)
        except BrowserError as exc:
            error = exc
        finally:
            try:
                self._send('Input.dispatchMouseEvent',
                           {**point, 'type': 'mouseReleased', 'buttons': 0})
            except BrowserError:
                pass  # 松开是善后，连接已死时不盖掉按下的原始错误
        if error:
            raise error

    def click_base(self, bx: float, by: float, base_width: float,
                   settle: float = 0.1) -> None:
        """按基准分辨率像素坐标点击：换算成视口归一化后走现有 click 序列。

        换算规则（JpGameDevice 只传数，换算与视口熔断都收在本层）：
        scale = clientWidth / base_width，视口像素 = 基准像素 × scale。
        先 check_view 再换算；落在当前视口之外的点（窗口变矮被裁掉的
        区域）抛 ValueError，绝不盲点——与 click 的越界校验同款。"""
        if (isinstance(bx, bool) or isinstance(by, bool)
                or not isinstance(bx, (int, float))
                or not isinstance(by, (int, float))
                or not isinstance(base_width, (int, float)) or base_width <= 0):
            raise ValueError('点击位置必须在游戏画面内')
        view = self.check_view()
        scale = view['clientWidth'] / base_width
        vx, vy = bx * scale, by * scale
        if not (0 < vx < view['clientWidth'] and 0 < vy < view['clientHeight']):
            raise ValueError('点击位置在当前视口之外')
        self.click(vx / view['clientWidth'], vy / view['clientHeight'],
                   settle=settle)

    def scroll(self, nx: float, ny: float, delta_y: int) -> None:
        """在画面内发送滚轮事件，避免拖动时按下选中列表项。"""
        if not (0 < nx < 1 and 0 < ny < 1):
            raise ValueError('滚动位置必须在游戏画面内')
        view = self.check_view()
        self._send('Input.dispatchMouseEvent', {
            'type': 'mouseWheel', 'x': nx * view['clientWidth'],
            'y': ny * view['clientHeight'], 'deltaX': 0, 'deltaY': delta_y,
        })

    def swipe(self, nx1: float, ny1: float, nx2: float, ny2: float,
              duration_ms: int = 400) -> None:
        """按画面归一化坐标拖拽（按下 → 插值移动若干步 → 松开）。

        与 click 同款校验、同款只发不等应答（理由见 _send 注释）。
        移动步数按时长分摊，每步之间 sleep，让页面看到一条连贯的
        拖动轨迹而不是瞬移。"""
        coords = (nx1, ny1, nx2, ny2)
        if (any(isinstance(v, bool) or not isinstance(v, (int, float))
                for v in coords)
                or not all(0 < v < 1 for v in coords)):
            raise ValueError('滑动位置必须在游戏画面内')
        view = self.check_view()
        w, h = view['clientWidth'], view['clientHeight']
        x1, y1, x2, y2 = nx1 * w, ny1 * h, nx2 * w, ny2 * h
        steps = max(2, min(24, int(duration_ms) // 40))
        step_s = duration_ms / 1000.0 / steps
        error = None
        try:
            self._send('Input.dispatchMouseEvent',
                       {'x': x1, 'y': y1, 'type': 'mousePressed',
                        'button': 'left', 'buttons': 1, 'clickCount': 1})
            time.sleep(step_s)
            for i in range(1, steps + 1):
                t = i / steps
                self._send('Input.dispatchMouseEvent',
                           {'x': x1 + (x2 - x1) * t, 'y': y1 + (y2 - y1) * t,
                            'type': 'mouseMoved', 'button': 'left',
                            'buttons': 1})
                time.sleep(step_s)
        except BrowserError as exc:
            error = exc
        finally:
            try:
                self._send('Input.dispatchMouseEvent',
                           {'x': x2, 'y': y2, 'type': 'mouseReleased',
                            'button': 'left', 'buttons': 0, 'clickCount': 1})
            except BrowserError:
                pass  # 松开是善后，连接已死时不盖掉移动途中的原始错误
        if error:
            raise error
