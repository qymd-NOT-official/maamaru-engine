import base64
import io

import pytest

from touken import jp_browser, jp_listener

GAME = {'id': 'game', 'type': 'page',
        'url': 'https://pc-play.games.dmm.com/play/tohken',
        'webSocketDebuggerUrl': 'ws://game'}
OTHER = {**GAME, 'id': 'game2'}


def _png_b64():
    from PIL import Image
    buf = io.BytesIO()
    Image.new('RGB', (4, 4), (10, 20, 30)).save(buf, 'PNG')
    return base64.b64encode(buf.getvalue()).decode()


class FakeSocket:
    def __init__(self, url, state):
        self.url = url
        self.state = state
        self.backlog = []
        self.calls = []
        self.closed = False
        self.broken = False
        self.fail_on = None

    def call(self, method, params=None, timeout=5.0):
        if self.broken:
            raise ConnectionError('CDP 连接已断开')
        self.calls.append((method, params or {}))
        if method == 'Page.getLayoutMetrics':
            return {'cssLayoutViewport': dict(self.state['view'])}
        if method == 'Page.captureScreenshot':
            return {'data': _png_b64()}
        if method == 'Page.getFrameTree':
            return {'frameTree': self.state.get(
                'frame_tree', {'frame': {'id': 'root', 'url': GAME['url']}})}
        if method == 'Page.createIsolatedWorld':
            return {'executionContextId': 7}
        if method == 'Runtime.evaluate':
            return {'result': {'value': self.state.get('kick_value', 'kicked')}}
        if method == 'Log.enable':
            self.backlog.extend(self.state.get('logs', {}).get(self.url, []))
        return {}

    def send(self, method, params=None):
        if self.broken:
            raise ConnectionError('CDP 连接已断开')
        self.calls.append((method, params or {}))
        if self.fail_on and (params or {}).get('type') == self.fail_on:
            raise ConnectionError('CDP 连接已断开')

    def close(self):
        self.closed = True


@pytest.fixture
def fake(monkeypatch):
    state = {'view': {'clientWidth': 1000, 'clientHeight': 600},
             'pages': [GAME], 'sockets': []}

    def make(url):
        socket = FakeSocket(url, state)
        state['sockets'].append(socket)
        return socket

    monkeypatch.setattr(jp_listener, '_http_json',
                        lambda path, timeout=2.0: state['pages'] if path == '/json/list' else None)
    monkeypatch.setattr(jp_listener, '_CdpSocket', make)
    return state


def test_connect_requires_game_page(fake):
    fake['pages'] = []
    with pytest.raises(jp_browser.BrowserError, match='未找到'):
        jp_browser.JpBrowser().connect()


def test_connect_rejects_multiple_game_pages(fake):
    fake['pages'] = [GAME, OTHER]
    with pytest.raises(jp_browser.BrowserError, match='只保留一个'):
        jp_browser.JpBrowser().connect()


def test_screenshot_returns_rgb_image(fake):
    with jp_browser.JpBrowser() as browser:
        image = browser.screenshot()
        assert image.mode == 'RGB' and image.size == (4, 4)
    assert fake['sockets'][0].closed


def test_startup_download_failure_reads_only_game_frame_and_ignores_previous_load(fake):
    wasm = 'https://static.touken-ranbu.jp/webgl/ja/354/game/touken.wasm.gz?ver=354'

    def error(code, at, url=wasm):
        return {'method': 'Log.entryAdded', 'params': {'entry': {
            'source': 'network', 'level': 'error', 'timestamp': at, 'url': url,
            'text': f'Failed to load resource: net::{code}',
        }}}

    in_game = 'ws://embedded-game'
    fail = error('ERR_CONTENT_LENGTH_MISMATCH', 1000)
    retry = error('ERR_CONNECTION_CLOSED', 1100)
    fake['pages'].append({'type': 'iframe', 'url': 'https://www.touken-ranbu.jp/webgl/ja/',
                          'webSocketDebuggerUrl': in_game})
    fake['logs'] = {in_game: [fail, fail, error('ERR_CONNECTION_CLOSED', 1090, 'https://example.test/touken.wasm.gz')]}
    with jp_browser.JpBrowser() as browser:
        assert browser.startup_download_failure() is None
        fake['logs'][in_game].append(retry)
        assert browser.startup_download_failure() == '文件长度不符、连接提前关闭'
        browser._reload_started_at = 1050
        assert browser.startup_download_failure() is None
        assert fake['sockets'][-1].closed
        assert fake['sockets'][-1].calls == [('Log.enable', {}), ('Log.disable', {})]


def test_view_change_trips_fuse_on_screenshot_and_click(fake):
    browser = jp_browser.JpBrowser().connect()
    fake['view'] = {'clientWidth': 1200, 'clientHeight': 600}
    with pytest.raises(jp_browser.BrowserError, match='尺寸已变化'):
        browser.screenshot()
    with pytest.raises(jp_browser.BrowserError, match='尺寸已变化'):
        browser.click(.5, .5)
    socket = fake['sockets'][0]
    assert not any(method == 'Input.dispatchMouseEvent' for method, _ in socket.calls)


def test_click_maps_normalized_point_full_sequence(fake):
    browser = jp_browser.JpBrowser().connect()
    browser.click(.8, .4)
    socket = fake['sockets'][0]
    events = [params for method, params in socket.calls
              if method == 'Input.dispatchMouseEvent']
    assert [params['type'] for params in events] == ['mouseMoved', 'mousePressed', 'mouseReleased']
    assert [params['buttons'] for params in events] == [0, 1, 0]
    assert all(params['x'] == 800 and params['y'] == 240 for params in events)


@pytest.mark.parametrize('x,y', [(0, .5), (1, .5), (-.1, .5), (True, .5), (.5, float('nan'))])
def test_click_rejects_point_outside_frame(fake, x, y):
    browser = jp_browser.JpBrowser().connect()
    with pytest.raises(ValueError):
        browser.click(x, y)


def test_press_failure_surfaces_original_error(fake):
    browser = jp_browser.JpBrowser().connect()
    socket = fake['sockets'][0]
    socket.fail_on = 'mousePressed'
    with pytest.raises(jp_browser.BrowserError, match='连接已断开'):
        browser.click(.5, .5)
    events = [params['type'] for method, params in socket.calls
              if method == 'Input.dispatchMouseEvent']
    # 连接已死，松开只能尽力而为；关键是不盖掉按下的原始错误
    assert events == ['mouseMoved', 'mousePressed']
    assert socket.closed


def test_reload_rebaselines_view(fake, monkeypatch):
    monkeypatch.setattr(jp_browser.time, 'sleep', lambda s: None)
    browser = jp_browser.JpBrowser().connect()
    fake['view'] = {'clientWidth': 1206, 'clientHeight': 755}  # 滚动条显隐级抖动
    browser.reload()
    socket = fake['sockets'][0]
    assert any(method == 'Page.reload' for method, _ in socket.calls)
    assert browser.base_view['clientWidth'] == 1206
    browser.screenshot()  # 不炸


def test_reload_never_stable_view_raises(fake, monkeypatch):
    monkeypatch.setattr(jp_browser.time, 'sleep', lambda s: None)
    browser = jp_browser.JpBrowser().connect()
    import itertools
    views = itertools.cycle([{'clientWidth': 1191, 'clientHeight': 740},
                             {'clientWidth': 1206, 'clientHeight': 755}])
    monkeypatch.setattr(browser, '_read_view', lambda: dict(next(views)))
    with pytest.raises(jp_browser.BrowserError, match='不稳定'):
        browser.reload(settle_timeout=0.2)


def test_relaxed_view_tolerates_flap_and_relocks(fake):
    browser = jp_browser.JpBrowser().connect()
    with browser.relaxed_view():
        fake['view'] = {'clientWidth': 1206, 'clientHeight': 755}
        browser.screenshot()  # 抖动不熔断
        browser.click(.5, .5)
    assert browser.base_view['clientWidth'] == 1206  # 退出时重锁基线
    fake['view'] = {'clientWidth': 800, 'clientHeight': 755}
    with pytest.raises(jp_browser.BrowserError, match='尺寸已变化'):
        browser.screenshot()  # 熔断恢复生效


def test_connection_drop_becomes_readable_error(fake):
    browser = jp_browser.JpBrowser().connect()
    fake['sockets'][0].broken = True
    with pytest.raises(jp_browser.BrowserError, match='连接已断开'):
        browser.screenshot()
    with pytest.raises(jp_browser.BrowserError, match='尚未连接'):
        browser.screenshot()


def test_error_messages_carry_no_connection_detail(fake):
    fake['sockets']  # silence
    browser = jp_browser.JpBrowser().connect()
    fake['sockets'][0].broken = True
    with pytest.raises(jp_browser.BrowserError) as caught:
        browser.screenshot()
    assert 'ws://' not in str(caught.value)


# ---- 基准分辨率像素点击（click_base）与拖拽（swipe） ----


def _mouse_events(socket):
    return [params for method, params in socket.calls
            if method == 'Input.dispatchMouseEvent']


def test_click_base_identity_when_view_matches_base(fake):
    browser = jp_browser.JpBrowser().connect()   # 视口 1000×600
    browser.click_base(800, 240, 1000)
    events = _mouse_events(fake['sockets'][0])
    assert [p['type'] for p in events] == ['mouseMoved', 'mousePressed', 'mouseReleased']
    assert all(p['x'] == 800 and p['y'] == 240 for p in events)


def test_click_base_scales_to_viewport(fake):
    """基准宽是视口两倍时，落点视口像素减半（窗口整体缩放）。"""
    browser = jp_browser.JpBrowser().connect()
    browser.click_base(800, 240, 2000)           # scale = 1000/2000 = 0.5
    events = _mouse_events(fake['sockets'][0])
    assert all(p['x'] == 400 and p['y'] == 120 for p in events)


def test_click_base_rejects_point_outside_viewport(fake):
    """窗口变矮裁掉的内容区：基准点落在视口外必须拒点，不盲点。"""
    browser = jp_browser.JpBrowser().connect()   # 视口高 600
    with pytest.raises(ValueError):
        browser.click_base(500, 700, 1000)       # vy=700 超出视口
    assert _mouse_events(fake['sockets'][0]) == []


def test_click_base_still_checks_view_fuse(fake):
    browser = jp_browser.JpBrowser().connect()
    fake['view'] = {'clientWidth': 1200, 'clientHeight': 600}
    with pytest.raises(jp_browser.BrowserError, match='尺寸已变化'):
        browser.click_base(500, 300, 1000)


def test_swipe_dispatches_press_move_release_sequence(fake, monkeypatch):
    monkeypatch.setattr(jp_browser.time, 'sleep', lambda s: None)
    browser = jp_browser.JpBrowser().connect()   # 视口 1000×600
    browser.swipe(0.2, 0.8, 0.8, 0.2, duration_ms=400)
    events = _mouse_events(fake['sockets'][0])
    types = [p['type'] for p in events]
    assert types[0] == 'mousePressed' and types[-1] == 'mouseReleased'
    assert set(types[1:-1]) == {'mouseMoved'} and len(types) >= 4
    assert (events[0]['x'], events[0]['y']) == (200, 480)       # 起点按下
    assert (events[-1]['x'], events[-1]['y']) == (800, 120)     # 终点松开
    moves = events[1:-1]
    assert all(p['buttons'] == 1 for p in events[:-1])          # 拖动中按住
    assert events[-1]['buttons'] == 0
    xs = [p['x'] for p in moves]                                # 插值单调逼近终点
    assert xs == sorted(xs) and abs(xs[-1] - 800) < 1e-9


def test_swipe_rejects_point_outside_frame(fake):
    browser = jp_browser.JpBrowser().connect()
    with pytest.raises(ValueError):
        browser.swipe(0.5, 0.5, 1.2, 0.5)
    assert _mouse_events(fake['sockets'][0]) == []


def test_swipe_press_failure_surfaces_original_error(fake, monkeypatch):
    monkeypatch.setattr(jp_browser.time, 'sleep', lambda s: None)
    browser = jp_browser.JpBrowser().connect()
    fake['sockets'][0].fail_on = 'mousePressed'
    with pytest.raises(jp_browser.BrowserError, match='连接已断开'):
        browser.swipe(0.2, 0.8, 0.8, 0.2)


# ---- 白页自救：启动链踹醒（kick_startup） ----

GADGET_TREE = {'frame': {'id': 'root', 'url': GAME['url']}, 'childFrames': [
    {'frame': {'id': 'gadget1',
               'url': 'https://osapi.dmm.com/gadgets/ifr?aid=825012'}},
]}
DEAD_TREE = {'frame': {'id': 'root', 'url': GAME['url']}, 'childFrames': [
    {'frame': {'id': 'dead1', 'url': 'chrome-error://chromewebdata/'}},
]}


@pytest.mark.parametrize('host', ['osapi.dmm.com', 'osapi.games.dmm.com'])
def test_kick_startup_evaluates_in_gadget_frame(fake, host):
    fake['frame_tree'] = {**GADGET_TREE, 'childFrames': [
        {'frame': {'id': 'gadget1', 'url': f'https://{host}/gadgets/ifr?aid=825012'}},
    ]}
    browser = jp_browser.JpBrowser().connect()
    assert browser.kick_startup() is True
    socket = fake['sockets'][0]
    worlds = [params for method, params in socket.calls
              if method == 'Page.createIsolatedWorld']
    evaluates = [params for method, params in socket.calls
                 if method == 'Runtime.evaluate']
    assert worlds == [{'frameId': 'gadget1'}]
    assert len(evaluates) == 1 and evaluates[0]['contextId'] == 7
    assert 'main.init' in evaluates[0]['expression']


def test_kick_startup_false_when_gadget_missing(fake):
    browser = jp_browser.JpBrowser().connect()   # 默认 frame_tree 只有根
    assert browser.kick_startup() is False
    socket = fake['sockets'][0]
    assert not any(method == 'Runtime.evaluate' for method, _ in socket.calls)


def test_kick_startup_false_when_gadget_is_error_shell(fake):
    fake['frame_tree'] = DEAD_TREE
    browser = jp_browser.JpBrowser().connect()
    assert browser.kick_startup() is False


def test_kick_startup_false_when_main_missing(fake):
    fake['frame_tree'] = GADGET_TREE
    fake['kick_value'] = 'no-main'
    browser = jp_browser.JpBrowser().connect()
    assert browser.kick_startup() is False


def test_kick_startup_true_when_game_frame_already_up(fake):
    """webgl 子框架已在 = 游戏活着：直接 True，不发 evaluate 不打扰它。"""
    fake['frame_tree'] = {'frame': {'id': 'root', 'url': GAME['url']}, 'childFrames': [
        {'frame': {'id': 'gadget1', 'url': 'https://osapi.dmm.com/gadgets/ifr?aid=825012'},
         'childFrames': [
             {'frame': {'id': 'webgl1',
                        'url': 'https://www.touken-ranbu.jp/webgl/iframe?device=1'}},
         ]},
    ]}
    browser = jp_browser.JpBrowser().connect()
    assert browser.kick_startup() is True
    socket = fake['sockets'][0]
    assert not any(method == 'Runtime.evaluate' for method, _ in socket.calls)
