"""离线分析脱敏请求。只读指定 JSON，按需输出缓存、渠道或压缩摘要。"""

import argparse
from collections import Counter, defaultdict
from decimal import Decimal, localcontext
import json
import sys


def unique_requests(rows):
    """相同 ID 只计一次。冲突版本在原位置断开相邻比较，不能跨过去配对。"""
    by_id = {}
    conflicts = set()
    duplicates = 0
    for row in rows:
        key = row["id"]
        if key not in by_id:
            by_id[key] = row
        elif row == by_id[key]:
            duplicates += 1
        else:
            conflicts.add(key)

    clean = [row for key, row in by_id.items() if key not in conflicts]
    ordered = clean
    if conflicts:
        # 同秒的冲突记录也要留在原来的位置，避免把断点移动到本秒末尾。
        ordered = []
        seen = set()
        for row in rows:
            key = row["id"]
            if key in conflicts:
                ordered.append(dict(row, kind="conflict"))
            elif key not in seen:
                seen.add(key)
                ordered.append(row)
    return clean, ordered, {"unique": len(clean), "duplicates": duplicates, "conflicts": len(conflicts)}


def timelines(rows):
    """同一时刻沿用导出顺序。未知时间或顺序的请求须在归一化时标明断点。"""
    sessions = defaultdict(list)
    for row in rows:
        sessions[row["session"]].append(row)
    for session, events in sessions.items():
        yield session, sorted(events, key=lambda r: r["ts"])


def cache_report(rows, top):
    """只用相邻、可比且历史仅追加的输入估计缺口，不假定上次输出可缓存。"""
    skipped = Counter()
    gaps = []
    pairs = 0
    for session, events in timelines(rows):
        previous = None
        for row in events:
            kind = row.get("kind", "normal")
            total, read = row.get("input"), row.get("read")
            route = (row.get("model"), row.get("route"), row.get("tier", "default"))
            if kind != "normal":
                skipped[kind] += 1
                previous = None
                continue
            if not session or not all(route) or not total or read is None or not 0 <= read <= total:
                skipped["incomplete"] += 1
                previous = None
                continue
            if previous is None or row.get("reset"):
                skipped["start_or_reset"] += 1
            elif route != previous[0]:
                skipped["route_change"] += 1
            elif total < previous[1]:
                skipped["shrink"] += 1
            else:
                pairs += 1
                gap = max(0, previous[1] - read)
                if gap:
                    gaps.append({"id": row["id"], "previous": previous[2], "growth": total - previous[1],
                                 "uncached": total - read, "gap": gap})
            previous = route, total, row["id"]
    gaps.sort(key=lambda item: item["gap"], reverse=True)
    return {"pairs": pairs, "skipped": skipped, "positive_gaps": len(gaps),
            "gap_tokens": sum(item["gap"] for item in gaps), "largest": gaps[:top]}


def paid_report(rows, tasks, complete):
    """按整项任务归属统计。未通过任务的费用也进入分子，保留缺失覆盖信息。"""
    by_task = defaultdict(list)
    for row in rows:
        by_task[row.get("task")].append(row)

    groups = {}
    excluded = Counter()
    for task in dict.fromkeys([*tasks, *by_task]):
        bills = by_task[task]
        routes = {r.get("route") for r in bills}
        if not task or not bills or not all(routes) or len(routes) != 1:
            mixed = task and len(routes) > 1 and all(routes)
            excluded["mixed" if mixed else "unassigned"] += len(bills)
            if not mixed:
                complete = False
            continue
        route = routes.pop()
        group = groups.setdefault(route, {"route": route, "tasks": 0, "accepted": 0, "unknown": 0,
                                         "requests": 0, "priced": 0, "paid": Decimal(0)})
        group["tasks"] += 1
        group["accepted"] += tasks.get(task) is True
        group["unknown"] += tasks.get(task) is None
        group["requests"] += len(bills)
        for row in bills:
            if row.get("paid") is not None:
                group["paid"] += Decimal(row["paid"])
                group["priced"] += 1

    ranking, partial = [], []
    for group in groups.values():
        if not group["unknown"]:
            group["acceptance_rate"] = Decimal(group["accepted"]) / group["tasks"]
        if complete and not group["unknown"] and group["accepted"] and group["requests"] == group["priced"]:
            group["per_accepted"] = group["paid"] / group["accepted"]
            ranking.append(group)
        else:
            partial.append(group)
    return {"complete": complete,
            "ranking": sorted(ranking, key=lambda g: (g["per_accepted"], g["route"])),
            "partial": sorted(partial, key=lambda g: g["route"]), "excluded_requests": excluded}


def price(row, plan, *, hit_rate=None, short=False):
    """总输入含缓存读写，按整笔判档。没有对应费率或用量时不折算为零。"""
    total, read, write, output = (row.get(k) for k in ("input", "read", "write", "output"))
    if None in (total, read, write, output) or min(total, read, write, output) < 0 or read + write > total:
        return None
    if hit_rate is not None and row.get("adjustable"):
        read = min(total - write, int(total * Decimal(hit_rate)))
    quantities = {"input": total - read - write, "read": read, "write": write, "output": output}
    for band in plan["bands"]:
        if not short and band.get("max_input") is not None and total > band["max_input"]:
            continue
        cost = Decimal(0)
        for name, count in quantities.items():
            if count:
                if band.get(name) is None:
                    return None
                cost += count * Decimal(band[name])
        # 附加费按已折算的每请求金额给出，避免重复乘倍率。
        return cost * Decimal(plan.get("multiplier", 1)) / 1_000_000 + Decimal(plan.get("fee", 0))
    return None


def relay_report(data, rows, conflicts):
    """实付、同用量换价和改变命中率三种口径分别排序，共享同一批请求。"""
    result = {"currency": data["currency"]}
    comparable = len({(r.get("model"), r.get("tier")) for r in rows}) <= 1
    result["mixed_model_or_tier"] = not comparable
    if "tasks" in data:
        complete = data.get("complete") is True and not conflicts and comparable
        result["historical"] = paid_report(rows, data["tasks"], complete)
    if "plans" not in data:
        return result

    adjusted = sum(bool(r.get("adjustable")) for r in rows)
    result["adjustable_requests"] = adjusted
    can_rank = bool(rows) and not conflicts and comparable
    for mode in ("same_usage", "scenario"):
        scenario = mode == "scenario"
        ranking, partial = [], []
        for plan in data["plans"]:
            if scenario and not adjusted:
                continue
            rate = plan.get("hit_rate") if scenario else None
            # 无目标站命中证据时只给各笔可变读取量的费用上下界，不参与排名。
            interval = scenario and rate is None
            amount = Decimal(0)
            upper = Decimal(0)
            missing = 0
            for row in rows:
                cost = price(row, plan, hit_rate=0 if interval else rate)
                other = price(row, plan, hit_rate=1) if interval else cost
                if cost is None or other is None:
                    missing += 1
                else:
                    amount += min(cost, other)
                    upper += max(cost, other)
            if interval:
                bounds = [amount, upper] if can_rank and not missing else None
                result.setdefault("cost_ranges", []).append(
                    {"route": plan["route"], "bounds": bounds, "unpriced": missing})
                continue
            item = {"route": plan["route"], "cost": amount, "unpriced": missing}
            if scenario:
                item["hit_rate"] = plan["hit_rate"]
            if missing or not can_rank:
                partial.append(item)
            else:
                ranking.append(item)
        if ranking or partial:
            result[mode] = {"ranking": sorted(ranking, key=lambda g: (g["cost"], g["route"])),
                            "partial": partial}
    return result


def compression_windows(events, top):
    """找同会话内任意连续三次完成时间相隔不超过一小时的区间，合并交叠部分。"""
    times = []
    intervals = []
    sources = Counter()
    ordinary = since = 0
    for row in events:
        kind = row.get("kind", "normal")
        if kind == "normal":
            ordinary += 1
            since += 1
        elif kind == "compact":
            sources[row.get("source") or "unknown"] += 1
            if times:
                intervals.append(since)
            times.append(row["ts"])
            since = 0

    windows = []
    first_index = 0
    for i in range(2, len(times)):
        start, end = times[i - 2], times[i]
        if end - start > 3600:
            continue
        if windows and start <= windows[-1]["end"]:
            windows[-1]["end"] = end
            windows[-1]["count"] = i - first_index + 1
        else:
            first_index = i - 2
            windows.append({"start": start, "end": end, "count": 3})
    return {"ordinary": ordinary, "compactions": len(times), "sources": sources,
            "per_100": round(100 * len(times) / ordinary, 2) if ordinary else None,
            "min_requests_between": min(intervals, default=None),
            "window_count": len(windows), "windows": windows[:top]}


def economics(case, rows, conflicts):
    """比较固定用量降档价差与新增压缩的边际开销。只使用可独立核实的费用。"""
    if "plan" in case:
        chosen = set(case["ids"])
        savings = Decimal(0)
        for row in rows:
            if row["id"] not in chosen:
                continue
            original = price(row, case["plan"])
            reduced = price(row, case["plan"], short=True)
            if original is None or reduced is None:
                return {"gross": None, "reason": "unpriced"}
            savings += original - reduced
            chosen.remove(row["id"])
        if chosen or conflicts:
            return {"gross": None, "reason": "incomplete_sample"}
    else:
        savings = Decimal(case["gross"])

    result = {"gross": savings}
    costs = case.get("per_extra", {})
    components = ("compression", "rebuild", "reread")
    if any(costs.get(k) is None for k in components):
        result["break_even_total_extra_cost"] = savings
        return result
    extra = sum(Decimal(costs[k]) for k in components)
    result["per_extra"] = extra
    result["net_scenarios"] = [{"extra_count": n, "net": savings - n * extra}
                               for n in case.get("counts", [1])]
    if extra > 0:
        result["break_even_count"] = savings / extra
    return result


def analyze(mode, data, top=10):
    """按需计算一个问题，只输出汇总、缺口和有限的脱敏样本。"""
    rows, ordered, report = unique_requests(data.get("requests", []))
    if mode == "cache":
        report.update(cache_report(ordered, top))
    elif mode == "relay":
        report.update(relay_report(data, rows, report["conflicts"]))
    elif mode == "compact":
        sessions = []
        # 仅有账单的记录可用于价差计算，缺少时间线时不能拼接到任意会话。
        timed = [r for r in rows if r.get("session") and r.get("ts") is not None]
        report["without_timeline"] = len(rows) - len(timed)
        for session, events in timelines(timed):
            summary = compression_windows(events, top)
            if summary["compactions"]:
                sessions.append({"session": session, **summary})
        sessions.sort(key=lambda s: (s["window_count"], s["compactions"]), reverse=True)
        report["frequent_sessions"] = sum(bool(s["window_count"]) for s in sessions)
        report["compactions"] = sum(s["compactions"] for s in sessions)
        report["sessions_with_compaction"] = len(sessions)
        report["sessions"] = sessions[:top]
        if "economics" in data:
            report["currency"] = data["currency"]
            report["estimate"] = economics(data["economics"], rows, report["conflicts"])
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("cache", "relay", "compact"))
    parser.add_argument("file", nargs="?", default="-", help="归一化 JSON 文件，默认从标准输入读取")
    parser.add_argument("--top", type=int, default=10, help="缓存缺口或压缩会话的展示数量")
    args = parser.parse_args()
    with localcontext() as context:
        context.prec = 40
        if args.file == "-":
            payload = json.load(sys.stdin, parse_float=Decimal)
        else:
            with open(args.file, encoding="utf-8") as stream:
                payload = json.load(stream, parse_float=Decimal)
        print(json.dumps(analyze(args.mode, payload, args.top), ensure_ascii=False, default=str))
