# -*- coding: utf-8 -*-
"""联队战公共刷圈流程。各服提供活动页面、委托、道具和战斗观察适配。

宿主使用公共安全出阵与二次确认，并提供远征交接、进度及可选记账接口。
"""

import time


class RaidLoopMixin:
    def raid_stream(self, max_rounds: int = 1, team_no: int = None,
                    use_triple: bool = True, max_buys: int = None,
                    difficulty_no: int = 4, auto_buy_ticket: bool = None,
                    auto_march: bool = None, rotate_captain: bool = None,
                    rotate_captain_margin: int = None):
        """
        流式跑联队战

        Args:
            max_rounds: 跑几圈（一圈 = 选难度到回到联队战界面）
            team_no: 部队编号，默认读配置 raid.team_no
            use_triple: 是否请当前服适配勾选三倍道具
            max_buys: 本次最多小判买几次手形（加班模式用），
                      不给就读配置 raid.max_buys_per_run
            auto_march: 支持时每圈挂自动行军委托，挂不上就回退手动打法；默认开
            rotate_captain: 每圈出阵前是否把疲劳最低的队员换到队长位
            rotate_captain_margin: 最低疲劳与现队长相差多少才换

        Yields:
            str: 执行状态消息
        """
        cfg = self.config.get("raid", {})
        if not cfg:
            yield "[RAID] 未配置联队战"
            return

        if max_buys is not None or auto_buy_ticket is not None:
            cfg = dict(cfg)
            if max_buys is not None:
                cfg["max_buys_per_run"] = max_buys
            if auto_buy_ticket is not None:
                cfg["auto_buy_ticket"] = bool(auto_buy_ticket)

        team_no = team_no or cfg.get("team_no", 3)
        team_error = self._raid_team_error(team_no)
        if team_error:
            yield team_error
            return

        if auto_march is None:
            auto_march = True
        if rotate_captain is None:
            rotate_captain = bool(cfg.get("rotate_captain", False))
        if rotate_captain_margin is None:
            rotate_captain_margin = int(cfg.get("rotate_captain_margin", 10))

        self._raid_takeover_remaining = None
        self._raid_points_after = None
        self._ticket_buys = 0  # 本次运行的小判买票计数

        entered = yield from self._raid_enter_stream(cfg)
        if not entered:
            return
        self.set_progress(f"raid:{entered}")
        march_cfg = self._raid_march_config(cfg, entered) if auto_march else None

        for round_no in range(1, max_rounds + 1):
            if self._expedition_takeover_requested():
                # 只在已确认上一圈结束的边界交接；当前圈尚未出发。
                self._raid_takeover_remaining = max_rounds - round_no + 1
                yield "[RAID] 🚩 远征排班请求接管：不开新圈，安全收工"
                return
            yield f"[RAID] ===== 第 {round_no}/{max_rounds} 圈 ====="

            shells_before = self._read_shells_total(cfg)
            self._raid_points_after = time.time()
            if not (yield from self._raid_open_team_stream(cfg, difficulty_no)):
                return

            departure_cfg = yield from self._raid_departure_config_stream(cfg, entered)
            if departure_cfg is None:
                return
            delegated = False

            def prepare_team():
                nonlocal delegated
                delegated = bool((yield from self._raid_auto_march_stream(march_cfg)))
                if not delegated:
                    yield "[RAID] 本圈回退手动打法"

            refill_state = {"used": False}
            max_buys_allowed = int(cfg.get("max_buys_per_run", 10))
            allow_refill = (bool(cfg.get("auto_buy_ticket", False))
                            and self._ticket_buys < max_buys_allowed)
            ok, _ = yield from self._safe_depart_stream(
                departure_cfg, team_no, "[RAID]", repair_threshold="heavy",
                auto_refill=allow_refill,
                rotate_captain=rotate_captain,
                rotate_captain_margin=rotate_captain_margin,
                prepare_team_stream=prepare_team if march_cfg else None,
                refill_state=refill_state)
            if refill_state["used"]:
                self._ticket_buys += 1
            if not ok:
                yield "[RAID] 出阵安全检查没通过，本次停止"
                return

            if use_triple:
                yield from self._raid_use_triple_stream(cfg, entered)

            if not self._confirm_departure(departure_cfg):
                self._save_raid_failure_frame("confirm_missing")
                yield "[RAID] 找不到出阵确认，已留图并停止"
                return
            yield "[RAID] 出发，进入战斗循环"

            round_done, battles = yield from self._raid_watch_round_stream(delegated)

            if round_done:
                if hasattr(self, "record_event"):
                    payload = {"difficulty": difficulty_no,
                               "sequence": round_no,
                               "battle_taps": battles,
                               "triple": bool(use_triple)}
                    shells_after = self._read_shells_total(cfg)
                    if shells_after is not None:
                        payload["shells_total"] = shells_after
                        if shells_before is not None:
                            gained = shells_after - shells_before
                            if 0 <= gained <= 100_000:
                                payload["shells"] = gained
                    self.record_event("raid.round_completed", **payload)
                yield f"[RAID] 第 {round_no} 圈结束"
            else:
                yield f"[RAID] ⚠️ 战斗循环超过安全上限，强制停（打了 {battles} 场），你去看看卡哪了"
                return

        yield "[RAID] 全部圈数跑完，收工"
