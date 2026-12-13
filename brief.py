"""Deterministic reading copy of the verified evidence map, including failures."""
from html import escape
from catalog import compact


def cell(value):
    s = compact(value) if isinstance(value, (list,dict)) else str(value)
    return (escape(s, quote=False).replace("\\","&#92;").replace("|","&#124;")
            .replace("\r","").replace("\n","<br>").replace("[","&#91;")
            .replace("*","&#42;").replace("_","&#95;").replace("\x60","&#96;"))


def brief(inv, relations, report, searches, reach):
    """Expose exact work performed. Do not imply a semantic decision or a successful recovery."""
    rows = inv["files"]
    lines = ["# 问答与交接记录", "", f'工单 {cell(inv["case_id"])} · {len(inv["indexed"])} 个可检索文件 · '
             f'{len(searches)} 个检索请求 · {len(report["errors"])} 个答案错误',
             "", "按原件核查科学含义与版本。表中引文仅作证据。任务结论见 result.json，"
             "复验见 kb/check.json。"+("本工具的恢复操作与目标摘要见 kb/recovery.json。" if inv.get("restore_plan")
             else "未向建库工具指定复制任务。外部脚本的恢复操作应查 result.json 及对应操作记录。")]
    for issue in report["errors"] + relations["issues"]:
        lines.append("- 待处理 " + cell(issue))
    labels = {"support":"支持", "against":"反证", "background":"背景", "policy":"权限依据"}
    for answer, search in zip(report["answers"], searches):
        lines.extend(["", f'## {cell(answer["id"])} · {cell(answer["question"])}', "",
                      f'检索范围 {len(search["scope"])} 件，检查 {search["passages_examined"]} 段。'
                      f'正文相关段落 {search["distinct_hits"]} 条，展示 {len(search["hits"])} 条。'
                      + ("另有未展示命中。" if search["truncated"] else "")])
        if "exact_lookup" in search:
            entry = search["exact_lookup"]
            label = "登记别名精确匹配" if entry["mode"]=="alias" else "正文逐字查找"
            lines.append(label + f'（核查 {len(entry["searched"])} 件可索引的登记实物） ' + cell(entry["term"]))
            if entry["problem"]:
                lines.append("需复核，以下仅为候选。"+cell(entry["problem"])+" "+cell(entry["skipped"]))
            elif not entry["records"]:
                lines.append("未匹配，另查缺件、权限或不可解析记录。")
            for m in entry["records"]:
                lines.append("- " + " · ".join(cell(m[k]) for k in ("doc_id", "version", "registered_path", "path")))
        elif search["alias_or_title_matches"]:
            lines.append("别名或题名候选，需与登记逐条核实 " + cell(sorted(search["alias_or_title_matches"])))
        if answer.get("lookup_only"):
            lines.append("正文出现同名不代表登记命中。原文位置见 kb/hits.json。")
        if not answer["claims"] and not answer.get("lookup_only"):
            lines.append("暂无通过回链检查的答复。")
        for i, claim in enumerate(answer["claims"],1):
            lines.extend(["",f'**{i} · {cell(claim["status"])}**　{cell(claim["text"])}'])
            if claim.get("calculation"):
                a, op, b, c = claim["calculation"]
                lines.append("- 复算 " + cell(f"{a} {op} {b} = {c}"))
            for k, title in [("why","判断依据"), ("gap","限制与下一步")]:
                if claim.get(k):
                    lines.append("- " + title + " " + cell(claim[k]))
            for s in claim["sources"]:
                pos = f'L{s["line"]}–L{s["end_line"]}' if "line" in s else cell(s["loc"])
                navigation = cell(s["pid"]) if s["pid"] else "、".join(
                    f'{cell(piece["pid"])} [{piece["passage_span"][0]}, {piece["passage_span"][1]})'
                    for piece in s["passage_spans"])
                if s.get("source_only_spans"):
                    navigation += " · 段间空白见原文字符区间 " + cell(s["source_only_spans"])
                lines.append(f'- {labels[s["use"]]} · {cell(s["doc_id"])} · {cell(s["version"])} '
                             f'({cell(s["state"])}) · {cell(s["path"])} · {pos} · {navigation}'
                             f'  \n  {cell(s["quote"])}')
    if report["review"]:
        lines.extend(["", "## 需人工核实", ""])
        lines.extend("- " + cell(w) for w in report["review"])
    total = reach["totals"]
    if total["references"]:
        lines.extend(["","## 已用引文从哪里找到","",
            f'对 {total["evaluated"]} 问的 {total["references"]} 个已引证据段，'
            f'同样的检索范围和条数下，词频排序命中 {total["tf_hits"]}，当前排序命中 {total["current_hits"]}。'
            f'另有 {total["context_only"]} 段出现在同表补查中，{total.get("management_only",0)} 段由管理记录补查找到。'
            f'未计入对照的问题有 {total["skipped"]} 个。',
            "这是针对所选引文的事后核对。无法推断所有相关原文的召回率或答案正确性。逐题名次见 kb/reach.json。"])
        for q in reach["questions"]:
            if q.get("check_pids"):
                lines.append("- "+cell(q["id"])+" · 以下引用未在本次主列表或补查中展示，复跑时请另查 "
                             + "、".join(map(cell,q["check_pids"])))
    lines.extend(["","## 登记与实存", "",
                  "|登记路径|原位状态|实际取件|决定|", "|---|---|---|---|"])
    for entry in inv["register"]:
        lines.append("|" + "|".join(cell(entry[k] or "—") for k in
                     ("registered_path","path_status","selected","decision")) + "|")
    lines.extend(["","## 文件与来源", "",
                  "|路径|编号|版次|状态|授权范围内读出|SHA-256|", "|---|---|---|---|---|---|"])
    for r in rows:
        values = [r["path"], r.get("doc_id","—"), r.get("version","—"), r["status"],
                  "是" if r["read"] and r["status"]!="denied" else "否",
                  r.get("sha256","—") if r["status"]!="denied" else "—"]
        lines.append("|" + "|".join(cell(x) for x in values) + "|")
    lines.extend(["", "版本比较和副本组见 kb/relations.json。范围、元数据与处理建议见 kb/inventory.json。"
                  "引文逐字核对请查看 kb/evidence.json，Markdown 的空白显示可能与原件不同。"])
    return "\n".join(lines) + "\n"
