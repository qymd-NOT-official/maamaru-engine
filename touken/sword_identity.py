"""两服共用的选刀依据。调用方负责限定名单范围和画面可见字段。"""

VISIBLE_FIELDS = ('level', 'tou_level', 'survival_max', 'recon')


def _number(value, default):
    return value if type(value) is int and value > 0 else default


def visible_identity(row, identity, *, parse=_number):
    """有装备加成时不能拿基础侦察或生存去比画面上的数值。"""
    artifact = any(row.get(key) for key in ('artifact_serial_id1', 'artifact_serial_id2'))
    geared = artifact or any(row.get(key) for key in (
        'equip_serial_id1', 'equip_serial_id2', 'equip_serial_id3', 'horse_serial_id'))
    return {'sword_catalog_id': identity[0], 'form': identity[2],
            'level': parse(row.get('level'), None),
            'tou_level': parse(row.get('ranbu_level'), None),
            'survival_max': None if artifact else parse(row.get('hp_max'), None),
            'recon': None if geared else parse(row.get('scout'), None)}


def distinguishable(target, other, fields=VISIBLE_FIELDS):
    """只有双方都读到且不同的数值才能排除另一振。"""
    return row_conflicts_target(other, target, fields)


def row_conflicts_target(row, target, match_fields):
    """行与目标在某字段上两边都有值且不一致 → True（冲突，排除）。
    任何一边缺值都不构成冲突（缺证据 ≠ 反证）。"""
    for field in match_fields:
        tv = target.get(field)
        if tv is None:
            continue
        if field == "name":
            rv = row.get("sword_catalog_id")
            if rv is not None and rv != target["sword_catalog_id"]:
                return True
        else:
            rv = row.get(field)
            if rv is not None and rv != tv:
                return True
    return False


def row_evidence_gaps(row, target, match_fields):
    """目标有值但行读不出的字段（唯一匹配时也要如实带出）。"""
    gaps = []
    for field in match_fields:
        if target.get(field) is None:
            continue
        if field == "name":
            if row.get("sword_catalog_id") is None:
                gaps.append("name")
        elif row.get(field) is None:
            gaps.append(field)
    return gaps
