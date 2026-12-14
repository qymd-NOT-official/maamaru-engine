# -*- coding: utf-8 -*-
"""日服导航底座（JpNavigator / Sally 基类）：画面识别 + 点击，无 OCR。

JpNavigator 是这层已实证的导航底座（画面分类、认了就点、启动序列、
黑屏/起手陌生自动刷新一次、卡死熔断），远征（jp_expedition）、
南瓜（jp_pumpkin）直接继承复用；Sally 在底座之上保留出阵共用件
（进图导航/选队页签/自动行军委托/盯行军/队伍数据门闩），
刷图（jp_sortie.JpSortie）与江户城（jp_edocastle.JpEdocastle）
继承后各自编排圈循环。面板出阵入口统一走 jp-sortie（日服合战场），
本模块不带独立玩法入口。

安全底线（复刻国服 _safe_depart_stream 的安全语义）：

- 只在认得出的画面上点击；认不出就停，绝不盲点。
- 行军中画面长时间不变且没回本丸 → 熔断（卡住比点错安全）。
- 行军途中出现任何弹窗一律停——重伤警告就是弹窗，绝不点「继续行军」。
- 出发前经队伍数据通道确认状态：重伤拦截、空队/不在待命/数据不新鲜一律停。
- 只打已攻略的图 + 自动行军：不开自动行军的出阵直接拒绝。
"""
from __future__ import annotations

import hashlib
import time

from . import jp_browser_probe as frames, jp_party, jp_vision
from .device_adapter import Point

# 点击目标一律「锚点模板 + 基准分辨率像素偏移」：固定归一化坐标在窗口
# 高度变化后会漂（2026-10-12 事故：窗口 1088→944，指揮标签点歪到编成），
# 锚点找得到，偏移就跟着对。偏移量都是基准空间（1508x1088）像素。
TEAM_TAB_OFFSETS = {                  # 部队页签，相对 team/depart 按钮中心
    1: (-1123, -581), 2: (-1001, -581), 3: (-878, -581),
    4: (-758, -581), 5: (-638, -581),
}
AUTOMARCH_OFFSET = (0, -230)          # 部队选择页「自動行軍」，相对 team/depart 中心
AUTOMARCH_CONFIRM_OFFSET = (151, 582) # 弹窗「依頼する」，相对弹窗标题
DIALOG_CLOSE_OFFSET = (434, -40)      # 弹窗右上 ✕，相对弹窗标题
BACK_ARROW_OFFSET = (118, -36)        # 编成页左上「↩」，相对 formation/label

NAV_TIMEOUT = 25.0                  # 每步导航认画面的上限
MARCH_TIMEOUT = 1500.0              # 一轮行军总上限
STUCK_SECONDS = 120.0               # 画面纹丝不动的熔断线
STORY_TAP_AT = (0.85, 0.66)         # 剧情翻页点击点（基准宽高比，台词框内右下）
STORY_TAP_LIMIT = 30                # 一段剧情最多帮点这么多下，点不完就停车
RELOAD_AFTER = 60.0                 # 导航时黑屏加载超过这么久就刷新一次页面自愈
BOOT_TIMEOUT = 900.0                # 刷新后重进本丸的上限（慢链路数据加载 + 公告连点都很耗时）
GREET_STABLE = 8.0                  # 登录问候画面稳定这么久才点中央跳过（要长过公告翻页间隙，别点进公告里）
UNKNOWN_STABLE = 8.0                # 起手未知画面稳定这么久就刷新页面重来
CHAIN_KICK_AFTER = 20.0             # 启动途中白页静止这么久就先踹启动链
PARTY_DATA_WAIT = 10.0              # 等队伍数据跟上的宽限（进出阵菜单后接口回填要一两拍）
PARTY_DATA_MAX_AGE = 180.0          # 队伍数据超过这么久没更新就不算数

# 画面分类：按优先级从上到下
# 注意 shiki_menu 必须排在 home 前面：指挥菜单是盖在本丸上的浮层，
# 本丸绿标依然可见，先认 home 会永远看不见菜单。
SCREENS = (
    ('loading', ('loading/sakura',)),
    # 公告须先于确认窗识别：公告美术图可能误中「はい／いいえ」。
    ('notice', ('notice/close', 'notice/hide-forever')),
    ('automarch_dialog', ('dialog/automarch-request',)),
    ('dialog', ('dialog/yes', 'dialog/no')),      # 两个按钮都中才算弹窗
    ('confirm', ('dialog/decline', 'dialog/accept')),  # 内番续班等 はい/いいえ 确认窗
    ('boot_arrow', ('boot/volume-arrow',)),       # 启动「音量注意」
    ('boot_honmaru', ('boot/honmaru-button',)),   # 标题页「本丸」按钮
    ('formation', ('formation/label',)),          # 编成页（停留现场，点 ↩ 回本丸）
    ('directory', ('directory/sally',)),          # 目录大页（不透明，景趣影响不到）
    ('shiki_menu', ('menu/sally',)),
    ('era', ('era/decide',)),
    ('map', ('map/team-select',)),
    ('team', ('team/depart',)),
    ('result', ('battle/result',)),
    ('field', ('march/advance',)),
    ('battle', ('battle/start',)),
    # 2026-12-11 日服 1-1 同源运行帧：白刃战红色标题和自动行军橙条同时出现。
    ('battle', ('battle/melee-banner', 'battle/automarch-status')),
    ('mapview', ('map/label',)),
    # 剧情/新刀获得画面（ADV 工具条的 ⚙+▶ 实心图标钮，跨场景 0.92+，
    # 120+ 实跑帧零误中；文字钮镂空透立绘，跨场景只有 0.85 擦线，不取）：
    # 委托行军中首次掉新刀会全屏插入这段剧情并停住行军（2026-11-17 实测
    # 浦島虎徹卡了 8 分钟）。线性剧情没有分支选项，盯梢认到就帮点翻页。
    ('story', ('story/toolbar',)),
    ('home', ('home/badge',)),
)
# 行军途中允许路过的画面；弹窗和回家单独处理。team 是出发按钮点完后的残留帧。
# story 不进放行集：两个盯梢循环都单独认它并帮点翻页，其它环节撞见仍按
# 陌生画面安全停车。
MARCH_PASSABLE = frozenset(
    {'loading', 'battle', 'result', 'field', 'mapview', 'team', 'unknown'})

# 导航点击路线：画面名 → ('hit', 模板, 说辞) 或 ('near', 锚点, 偏移, 说辞)。
# 出阵/远征各自一张表，共用 _navigate 的弹窗处理/黑屏刷新/卡死熔断。
SALLY_ROUTE = {
    'home': ('hit', 'home/catalog', '目录按钮'),
    'directory': ('hit', 'directory/sally', '目录出阵入口'),
    'formation': ('near', 'formation/label', BACK_ARROW_OFFSET, '编成页返回箭头'),
    'shiki_menu': ('hit', 'menu/sally', '出阵入口'),
    'era': ('hit', 'era/decide', '时代决定'),
    'map': ('hit', 'map/team-select', '部队选择入口'),
}


class SallyStop(RuntimeError):
    """出阵中止；文案面向玩家。"""


def _digest(image) -> str:
    return hashlib.sha256(image.tobytes()).hexdigest()


class JpNavigator:
    """日服画面导航底座：画面分类、认了就点、启动序列、黑屏/陌生自动刷新、
    卡死熔断。出阵（Sally）与远征（jp_expedition.JpExpedition）共用这套
    已实证的目录接续与安全语义，route 表决定每层画面点什么。"""

    SCREENS = SCREENS

    def __init__(self, device, log=print, poll: float = 2.0,
                 stuck_seconds: float = STUCK_SECONDS,
                 save_debug=None):
        self.device = device
        self.log = log
        self.poll = poll
        self.stuck_seconds = stuck_seconds
        self._save_debug = save_debug or self._default_save_debug
        self._next_startup_diagnosis = 0.0
        self._startup_ready = False

    @staticmethod
    def _default_save_debug(image) -> None:
        try:
            path = frames.JP_DATA_DIR / 'debug' / 'frames' / f"sally-stop-{time.strftime('%Y%m%d-%H%M%S')}.png"
            path.parent.mkdir(parents=True, exist_ok=True)
            image.save(path)
        except OSError:
            pass

    # ---- 画面识别 ----

    def classify(self, image) -> str:
        """认当前画面；认不出返回 'unknown'。"""
        if jp_vision.near_black(image) or jp_vision.mostly_dark(image):
            return 'loading'
        normalized = jp_vision.normalize_frame(image)
        for name, templates in self.SCREENS:
            try:
                hits = [jp_vision.match(normalized, jp_vision.load_template(t))
                        for t in templates]
                if name == 'notice' and hits[0] and not hits[1]:
                    # 2026-12-11 多张登录公告同源取样：部分无绿条，改验
                    # 同一公告面板左上白框。只在关闭钮左侧的预期范围找。
                    close = hits[0]
                    x, y = close.nx - .71, close.ny - .03
                    if x >= 0 and y >= 0:
                        roi = (x, y, .09, .08)
                        if jp_vision.match(normalized, jp_vision.load_template('notice/login-corner'), roi=roi):
                            return name
                        # DMM 的外层广告可能遮住「今後表示しない」。此款公告保留白色边框。
                        if jp_vision.match(normalized, jp_vision.load_template('notice/login-frame-corner'),
                                           roi=roi, threshold=.94):
                            return name
            except jp_vision.TemplateNotFound:
                continue
            if hits and all(hits):
                return name
        return 'unknown'

    def _tap_story(self, count: int) -> None:
        """剧情/新刀获得画面的翻页点击：落在台词框内右下翻页区。

        这类画面是线性 ADV（没有分支选项），翻页区点击只会推进台词；
        真撞上带选项的陌生剧情点不动，到 STORY_TAP_LIMIT 就安全停车。"""
        base_w, base_h = jp_vision.base_size()
        self.device.click(Point(int(base_w * STORY_TAP_AT[0]),
                                int(base_h * STORY_TAP_AT[1])))
        self.log(f'剧情/新刀获得画面，帮点翻页（第 {count} 下）…')

    defer_expedition_return = False

    def _handle_expedition_return(self, scene):
        from .flows.expedition_collect_jp import clear_return
        return clear_return(self, scene, defer=self.defer_expedition_return)

    def _wait(self, targets: frozenset[str], timeout: float,
              passable: frozenset[str], what: str) -> str:
        """轮询画面直到命中 targets；弹窗立即中止，卡死超时熔断。"""
        deadline = time.monotonic() + timeout
        reloaded = False
        last = (None, None)          # (screen, digest)
        last_change = time.monotonic()
        while time.monotonic() < deadline:
            image = self.device.screenshot(force=True)
            screen = self.classify(image)
            if 'home' in targets and self._handle_expedition_return(screen):
                return 'home'
            if screen in targets:
                return screen
            if screen == 'unknown' and not reloaded and self._reload_updated_data(image):
                reloaded = True
                self._boot_to_home()
                deadline = time.monotonic() + NAV_TIMEOUT * 5
                continue
            if screen == 'dialog':
                # 弹窗也存证：回城途中的升级窗等一瞬即逝，没图永远查不清
                # （2026-11-17 江户城回活动页时撞见未知弹窗，现场没留下来）。
                self._save_debug(image)
                raise SallyStop(f'{what}时出现了确认弹窗，已停止；请人工查看游戏（截图已存到 debug）')
            if screen not in passable:
                self._save_debug(image)
                raise SallyStop(f'{what}时遇到了不认识的画面，已停止（截图已存到 debug）')
            digest = _digest(image)
            if (screen, digest) != last:
                last = (screen, digest)
                last_change = time.monotonic()
            elif time.monotonic() - last_change > self.stuck_seconds:
                self._save_debug(image)
                raise SallyStop(f'{what}时画面超过 {int(self.stuck_seconds)} 秒没有变化，已停止')
            time.sleep(self.poll)
        raise SallyStop(f'{what}超时，已停止；请人工查看游戏')

    def _click_hit(self, template: str, what: str, image=None) -> None:
        """在已确认的画面上找模板并点其中心。

        默认重新取一帧；调用方若刚分类过某帧（如启动序列）应把它传进来——
        音量箭头是动的，重新取帧可能抓到另一个动画相位导致匹配失败。"""
        if image is None:
            image = self.device.screenshot(force=True)
        hit = jp_vision.find(image, template)
        if not hit:
            raise SallyStop(f'{what}的按钮没认出来，已停止；请人工查看游戏')
        w, h = jp_vision.normalize_frame(image).size
        self.device.click(Point(int(hit.nx * w), int(hit.ny * h)))

    def _click_near(self, anchor: str, offset: tuple[float, float],
                    what: str, image=None) -> None:
        """点锚点模板中心 + 基准分辨率像素偏移处。

        用于没有独立模板价值的固定按钮（页签、弹窗按钮、返回箭头）：
        窗口高度变化只是视口裁剪，内容相对位置不变，锚点命中偏移就对。"""
        if image is None:
            image = self.device.screenshot(force=True)
        normalized = jp_vision.normalize_frame(image)
        hit = jp_vision.match(normalized, jp_vision.load_template(anchor),
                              name=anchor)
        if not hit:
            raise SallyStop(f'{what}没认出来，已停止；请人工查看游戏')
        w, h = normalized.size
        self.device.click(Point(int(hit.nx * w + offset[0]),
                                int(hit.ny * h + offset[1])))

    # ---- 出阵流程 ----

    def _check_startup_download(self, image=None, *, force=False) -> None:
        now = time.monotonic()
        check = getattr(self.device, 'startup_download_failure', None)
        if (self._startup_ready or not callable(check)
                or (not force and now < self._next_startup_diagnosis)):
            return
        self._next_startup_diagnosis = now + UNKNOWN_STABLE
        reason = check()
        if reason:
            if image is not None:
                self._save_debug(image)
            raise SallyStop(f'日服启动文件下载失败（WASM：{reason}），已停止。'
                            '请等连接稳定后刷新日服游戏页。')

    def _startup_screen(self):
        from .jp_browser import BrowserError
        try:
            image = self.device.screenshot(force=True)
        except (BrowserError, TimeoutError):
            self._check_startup_download(force=True)
            raise
        screen = self.classify(image)
        if screen in ('home', 'directory', 'shiki_menu', 'formation', 'era', 'map', 'team'):
            self._startup_ready = True
        elif screen in ('unknown', 'loading'):
            self._check_startup_download(image)
        return image, screen

    def _reload_updated_data(self, image):
        """日服换日提示。仅在导航或启动时核对标题、两行正文及唯一重载按钮。"""
        from . import jp_ocr
        if getattr(image, 'width', None) != 1508 or image.height < 715:
            return False
        area = image.crop((406, 230, 1085, 715))
        if not (min(area.getpixel((40, 50))[:3]) > 190
                and area.getpixel((250, 405))[1] > 120
                and area.getpixel((250, 405))[2] < 100):
            return False
        tokens = jp_ocr.read_tokens(area)
        expected = ('データ更新', 'データが更新されました', 'タイトルへ戻ります', '再読み込み')
        if (len(tokens) != 4 or any(text != target or score < .93 or abs(x - 340) > 30
                                   or abs(y - row) > 15
                                   for (text, score, x, y), target, row in
                                   zip(tokens, expected, (34, 193, 239, 407)))):
            return False
        self.log('日服数据已更新，重新进入本丸')
        self.device.click(Point(round(406 + tokens[-1][2]), round(230 + tokens[-1][3])))
        time.sleep(3)
        return True

    def _handle_boot_interruption(self, image, screen):
        return False

    def _boot_to_home(self) -> None:
        """刷新后的启动序列：音量注意 → 标题页「本丸」按钮 → 进本丸。

        启动途中会路过白屏/黑屏/读条等认不出的画面，一律只等不点；
        只点认得的两个按钮（音量提示的绿色箭头、标题页的本丸）。
        导航期间视口读数会随滚动条显隐抖动，这里放宽尺寸熔断，
        回本丸后自动重锁基线。"""
        self._startup_ready = False
        self._next_startup_diagnosis = 0.0
        deadline = time.monotonic() + BOOT_TIMEOUT
        last = (None, None)
        last_change = time.monotonic()
        entered = False                   # 已点过标题页本丸按钮
        greeted = False                   # 登录问候已点过
        kicked = False                    # 已踹过启动链（白页自救）
        rescue_reloaded = False           # 白页自救已额外刷新过（仅此一次）
        unknown_since: float | None = None  # 进入未知画面的时刻
        departed = False                  # 已看到旧画面消失（防刷新前的残留帧被误当「到本丸了」）
        with self.device.relaxed_view():
            while time.monotonic() < deadline:
                image, screen = self._startup_screen()
                if screen != 'home':
                    departed = True
                elif not departed:
                    time.sleep(self.poll)
                    continue
                if self._handle_expedition_return(screen):
                    return
                if screen == 'home':
                    self.log('游戏已重新进入本丸')
                    return
                if self._handle_boot_interruption(image, screen):
                    time.sleep(self.poll)
                    continue
                if screen == 'dialog':
                    raise SallyStop('游戏重新启动时出现了确认弹窗，已停止；请人工查看游戏')
                if screen == 'boot_arrow':
                    self._click_hit('boot/volume-arrow', '音量提示箭头', image=image)
                elif screen == 'boot_honmaru':
                    self._click_hit('boot/honmaru-button', '标题页本丸按钮', image=image)
                    entered = True
                elif screen == 'confirm':
                    self.log('确认窗默认选否，继续')
                    self._click_hit('dialog/decline', '确认窗いいえ', image=image)
                elif screen == 'notice':
                    self.log('公告栏开着，点掉继续')
                    self._click_hit('notice/close', '公告栏关闭', image=image)
                elif (entered and not greeted and screen == 'unknown'
                        and unknown_since is not None
                        and time.monotonic() - unknown_since > GREET_STABLE):
                    # 点过本丸按钮后的合理落点只有登录问候（近侍无 UI 全身像）。
                    # 它没有可匹配的固定元素，认图无解——此处上下文收敛，
                    # 等画面稳定 4 秒后点一次内容中央（基准空间中点；视口裁剪
                    # 下内容坐标不变）跳过问候。只点这一次；若猜错画面，公告栏
                    # 会被认出点掉，其余陌生画面不动会触发卡死熔断，安全停车。
                    self.log('跳过登录问候…')
                    base_w, base_h = jp_vision.base_size()
                    self.device.click(Point(base_w // 2, base_h // 2))
                    greeted = True
                elif (not entered and screen == 'unknown'
                        and unknown_since is not None
                        and time.monotonic() - unknown_since > CHAIN_KICK_AFTER):
                    # 白壳页：刷新后游戏启动链没起来（框架加载失败或初始化
                    # 没被调用），画面永远是静止白页，干等只会撞卡死熔断。
                    # 先纯协议层踹启动链（不动鼠标键盘）；链已死或踹了没
                    # 反应，才额外刷新一次重骰（导航那次之外仅此一次，
                    # 之后仍起不来就交给卡死熔断安全停车）。
                    alive = False
                    if not kicked:
                        kicked = True
                        self.log('游戏启动链没起来，尝试唤醒…')
                        try:
                            alive = self.device.kick_startup()
                        except Exception:
                            alive = False
                        if alive:
                            # 只宽限下一次踹链判定，不动卡死计时：
                            # 画面真冻住（加载卡死）时熔断要照常生效。
                            unknown_since = None
                    if not alive and not rescue_reloaded:
                        rescue_reloaded = True
                        kicked = False
                        unknown_since = None
                        last_change = time.monotonic()
                        self.log('启动链唤不醒，再刷新一次页面…')
                        self.device.reload()
                unknown_since = (unknown_since if screen == 'unknown' else None)
                if unknown_since is None and screen == 'unknown':
                    unknown_since = time.monotonic()
                digest = _digest(image)
                if (screen, digest) != last:
                    last = (screen, digest)
                    last_change = time.monotonic()
                elif time.monotonic() - last_change > self.stuck_seconds:
                    self._save_debug(image)
                    raise SallyStop('游戏重新启动时画面卡住不动了，已停止；请人工查看游戏')
                time.sleep(self.poll)
        image, _ = self._startup_screen()
        self._check_startup_download(image, force=True)
        self._save_debug(image)
        raise SallyStop('游戏重新启动超时，已停止；请人工查看游戏')

    def _navigate(self, route: dict, targets: frozenset, what: str) -> str:
        """沿 route 表走到 targets 之一；弹窗即停、卡死熔断。

        支持从本丸/目录/指挥菜单/时代/地域/编成任意一层接续；黑屏加载过久
        或起手就认不出时自动刷新一次页面重走启动序列（各一次，绝不反复刷）。
        只点 route 里认得出的按钮；认不出/素材缺失就安全停车（截图存 debug）。"""
        deadline = time.monotonic() + NAV_TIMEOUT * 5
        last = (None, None)
        last_change = time.monotonic()
        loading_since: float | None = None
        unknown_since: float | None = None
        progressed = False              # 已经点过东西（导航有进展）
        reloaded = False
        while time.monotonic() < deadline:
            image, screen = self._startup_screen()
            if self._handle_expedition_return(screen):
                last_change = time.monotonic()
                unknown_since = None
                continue
            if screen in targets:
                return screen
            if screen == 'unknown' and not reloaded and self._reload_updated_data(image):
                reloaded = True
                self._boot_to_home()
                deadline = time.monotonic() + NAV_TIMEOUT * 5
                continue
            if screen == 'dialog':
                # 弹窗也存证：回城途中的升级窗等一瞬即逝，没图永远查不清
                # （2026-11-17 江户城回活动页时撞见未知弹窗，现场没留下来）。
                self._save_debug(image)
                raise SallyStop(f'{what}时出现了确认弹窗，已停止；请人工查看游戏（截图已存到 debug）')
            if screen == 'loading':
                unknown_since = None
                if loading_since is None:
                    loading_since = time.monotonic()
                elif not reloaded and time.monotonic() - loading_since > RELOAD_AFTER:
                    self._check_startup_download(image, force=True)
                    self.log('游戏黑屏加载太久，自动刷新一次页面…')
                    self.device.reload()
                    reloaded = True
                    self._boot_to_home()
                    deadline = time.monotonic() + NAV_TIMEOUT * 5
                    loading_since = None
                    continue
                time.sleep(self.poll)
                continue
            if screen == 'unknown' and progressed:
                # 编成/返城可能有短暂空白转场。只等画面稳定，绝不盲点或重载。
                if unknown_since is None:
                    unknown_since = time.monotonic()
                if time.monotonic() - unknown_since < UNKNOWN_STABLE:
                    time.sleep(self.poll)
                    continue
            if screen == 'unknown' and not progressed:
                # 起手就认不出（登录问候/滞留陌生页）：原地等一小会儿，
                # 还不认识就刷新一次重走启动序列；导航有进展后再撞见
                # 未知画面仍按安全停车处理。
                loading_since = None
                if unknown_since is None:
                    unknown_since = time.monotonic()
                    time.sleep(self.poll)
                    continue
                if time.monotonic() - unknown_since <= UNKNOWN_STABLE:
                    time.sleep(self.poll)
                    continue
                if not reloaded:
                    self._check_startup_download(image, force=True)
                    self.log('当前画面认不出，刷新一次页面重来…')
                    self.device.reload()
                    reloaded = True
                    self._boot_to_home()
                    deadline = time.monotonic() + NAV_TIMEOUT * 5
                    unknown_since = None
                    time.sleep(self.poll)
                    continue
                # 刷新后依旧认不出 → 落到下面安全停车
            else:
                loading_since = None
                unknown_since = None
            if screen == 'notice':
                self.log('公告栏开着，点掉继续')
                self._click_hit('notice/close', '公告栏关闭', image=image)
            elif screen == 'confirm':
                self.log('确认窗默认选否，继续')
                self._click_hit('dialog/decline', '确认窗いいえ', image=image)
            elif screen in route:
                action = route[screen]
                try:
                    if action[0] == 'hit':
                        self._click_hit(action[1], action[2], image=image)
                    else:
                        self._click_near(action[1], action[2], action[3],
                                         image=image)
                except jp_vision.TemplateNotFound as exc:
                    self._save_debug(image)
                    raise SallyStop(f'{what}需要的素材还没标定（{exc}），已停止')
            else:
                self._save_debug(image)
                raise SallyStop(f'{what}时遇到了不认识的画面，已停止（截图已存到 debug）')
            progressed = True
            digest = _digest(image)
            if (screen, digest) != last:
                last = (screen, digest)
                last_change = time.monotonic()
            elif time.monotonic() - last_change > self.stuck_seconds:
                self._save_debug(image)
                raise SallyStop('导航时画面卡住不动了，已停止；请人工查看游戏')
            time.sleep(self.poll)
        raise SallyStop(f'{what}超时，已停止；若游戏一直黑屏请手动刷新页面后重试')


class Sally(JpNavigator):
    """出阵共用件底座：进图导航、选队页签、自动行军委托、盯行军、
    队伍数据门闩。device 只需 screenshot(force=...) 与 click(Point)
    （基准分辨率像素，见 game_device.GameDevice）。

    多轮编排由子类各自实现：jp_sortie.JpSortie（日服合战场）、
    jp_edocastle.JpEdocastle（江户城）。"""

    def _navigate_to_team(self) -> None:
        """走到部队选择页。支持从本丸/目录/指挥菜单/时代/地域/编成任意一层接续。

        本丸一律走「目録」大页进出阵：目录页不透明，景趣怎么换都影响不到；
        指挥菜单是半透明浮层，模板会被景趣透出来的背景干扰（2026-10-12 西式
        景趣事故），只作为菜单已被手动打开时的接续路径。

        黑屏加载（转场/挂起后页面重载）是正常路过的画面；但持续黑屏超过
        RELOAD_AFTER 说明游戏多半挂在加载上（闲置掉线、渲染上下文丢失），
        自动刷新一次页面让它重进本丸。起手就认不出的画面（登录问候、滞留
        陌生页）同理等 UNKNOWN_STABLE 后刷新一次。刷新后仍认不出则安全停止。"""
        self._navigate(SALLY_ROUTE, frozenset({'team'}), '前往出阵')

    def _select_team(self, team_no: int) -> None:
        self._click_near('team/depart', TEAM_TAB_OFFSETS[team_no],
                         f'部队{"一二三四五"[team_no - 1]}页签')
        time.sleep(1.0)

    def _enable_automarch(self) -> None:
        self._click_near('team/depart', AUTOMARCH_OFFSET, '自动行军按钮')
        try:
            self._wait(frozenset({'automarch_dialog'}), NAV_TIMEOUT,
                       frozenset({'loading', 'team'}), '打开自动行军')
        except SallyStop:
            raise SallyStop('自动行军设置没打开；如果是第一次用，请手动点一次「自動行軍」看完说明')
        self._click_near('dialog/automarch-request', AUTOMARCH_CONFIRM_OFFSET,
                         '自动行军依頼する')
        time.sleep(1.0)
        self._click_near('dialog/automarch-request', DIALOG_CLOSE_OFFSET,
                         '关闭自动行军弹窗')
        self._wait(frozenset({'team'}), NAV_TIMEOUT,
                   frozenset({'loading', 'automarch_dialog'}), '返回部队选择')

    def _check_march_interrupt(self, screen, image) -> None:
        if screen == 'dialog':
            raise SallyStop('行军途中出现了确认弹窗（可能是重伤警告），已停止；请人工查看游戏')

    def _watch_march(self) -> None:
        """盯行军：回家即完成；弹窗/卡死/超时立即停。

        首次掉新刀的全屏剧情会停住行军：认到 story 就帮点翻页
        （线性剧情无分支），点 STORY_TAP_LIMIT 下还翻不完才停车。"""
        self.log('行军中（自动行军）…')
        deadline = time.monotonic() + MARCH_TIMEOUT
        last = (None, None)
        last_change = time.monotonic()
        last_beat = 0.0
        story_taps = 0
        while time.monotonic() < deadline:
            image = self.device.screenshot(force=True)
            screen = self.classify(image)
            if screen == 'home':
                return
            self._check_march_interrupt(screen, image)
            if screen == 'story':
                story_taps += 1
                if story_taps > STORY_TAP_LIMIT:
                    self._save_debug(image)
                    raise SallyStop(
                        '剧情画面点了很多下都翻不完，已停止；请人工查看游戏（截图已存到 debug）')
                self._tap_story(story_taps)
                last = (None, None)
                last_change = time.monotonic()
                time.sleep(self.poll)
                continue
            if screen not in MARCH_PASSABLE:
                self._save_debug(image)
                raise SallyStop('行军途中遇到了不认识的画面，已停止（截图已存到 debug）')
            digest = _digest(image)
            if (screen, digest) != last:
                last = (screen, digest)
                last_change = time.monotonic()
            elif screen != 'battle' and time.monotonic() - last_change > self.stuck_seconds:
                self._save_debug(image)
                raise SallyStop('画面长时间没有变化，可能行军停住了，已停止；请人工查看游戏')
            if time.monotonic() - last_beat > 30:
                self.log('仍在行军…')
                last_beat = time.monotonic()
            time.sleep(self.poll)
        raise SallyStop('行军超过 25 分钟仍未回本丸，已停止；请人工查看游戏')

    def _await_party_data(self, watch, *, after=None):
        """等一份新鲜的队伍数据；宽限内没等到返回 None。

        队伍数据随「进出阵菜单」由游戏自己拉取：正常导航到部队页时它
        早已落袋，宽限只是等后台线程把响应收完；起手就停在部队页则
        根本没有新数据，等也白等，由调用方刷新页面重拿。"""
        deadline = time.monotonic() + PARTY_DATA_WAIT
        while True:
            latest = watch.latest()
            if (latest and (after is None or latest[0] > after)
                    and 0 <= time.time() - latest[0] <= PARTY_DATA_MAX_AGE):
                return latest
            if time.monotonic() >= deadline:
                return None
            time.sleep(self.poll)

    def _check_party(self, watch, team_no: int, latest) -> None:
        """出发前确认队伍状态：重伤拦截，空队/不在待命/数据不新鲜一律停。"""
        numeral = '一二三四五'[team_no - 1]
        if latest is None:
            raise SallyStop('没能确认部队状态，已停止；请刷新游戏页面后重试')
        captured_at, payload = latest
        status = jp_party.party_status(payload, team_no)
        if status is None:
            raise SallyStop(f'没能认出部队{numeral}的编制，已停止；请人工查看游戏')
        if status != 1:
            raise SallyStop(f'部队{numeral}现在不在本丸待命（可能在远征或出阵中），已停止')
        snapshot = jp_party.build_team_snapshot(payload, team_no, now=captured_at)
        if snapshot is None or not snapshot.injury_known:
            raise SallyStop(f'没能确认部队{numeral}的成员状态，已停止；请人工查看游戏')
        heavy = [m for m in snapshot.members if m.injury == '重伤']
        if heavy:
            names = '、'.join(m.name or f'#{m.serial_id}' for m in heavy)
            raise SallyStop(f'{names}现在是重伤，继续出阵可能就毁了，已停止；'
                            '请先手入或换人')
        hurt = [m for m in snapshot.members if m.injury]
        if hurt:
            self.log('带伤出发：' + '、'.join(
                f'{m.name or m.serial_id}（{m.injury}）' for m in hurt))

