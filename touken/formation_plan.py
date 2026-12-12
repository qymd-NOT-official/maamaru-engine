"""两服共用的预设调人顺序。只操作明确指定的位置及临时空队。"""
from dataclasses import dataclass


class Conflict(ValueError):
    pass


@dataclass(frozen=True)
class Move:
    dest: tuple[int, int]
    serial: str
    source: tuple[int, int] | None

    def after(self, current):
        result = dict(current)
        if self.source:
            del result[self.source]
        result[self.dest] = self.serial
        return result


def plan_moves(current, team, desired, ready, *, allow=False, reserved=()):
    if team not in ready:
        raise Conflict(f'第{team}部队未确认待命')
    if len(set(current.values())) != len(current) or len(set(desired.values())) != len(desired):
        raise Conflict('同一振重复出现，请核对编队')
    pending = {slot: serial for slot, serial in sorted(desired.items())
               if current.get((team, slot)) != serial}
    original = {t for t, _ in current}
    moves = []
    while pending:
        positions = {value: pos for pos, value in current.items()}
        for slot, serial in pending.items():
            source = positions.get(serial)
            if source and source[0] == team:
                if source[1] not in pending:
                    raise Conflict(f'第{team}部队{source[1]}号位未指定替换，不能抽走成员')
                continue
            if source:
                other, index = source
                if allow is not True:
                    raise Conflict(f'{slot}号位成员在第{other}部队，未允许跨队调人')
                if other in reserved:
                    raise Conflict(f'后续任务要用第{other}部队，不能从这里调人')
                if other not in ready:
                    raise Conflict(f'第{other}部队未确认待命，不能调人')
                if index == 1 and other in original:
                    raise Conflict(f'不能抽走第{other}部队的队长')
            move = Move((team, slot), serial, source)
            del pending[slot]
            break
        else:
            # 剩下的都是队内循环，暂存一名队员即可逐个释放目标。
            empty = sorted(set(ready) - original - {team} - set(reserved)
                           - {t for t, _ in current})
            if allow is not True or not empty:
                raise Conflict('队内互换需要允许跨队调人并留一支待命空队，请手动调位')
            index = max(pending)
            move = Move((empty[0], 1), current[team, index], (team, index))
        current = move.after(current)
        moves.append(move)
    return moves
