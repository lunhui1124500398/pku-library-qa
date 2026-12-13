# 从科研资料到逐条可核查的答案

版本 1.6。按 [SKILL.md](SKILL.md) 在工作目录映射原登记与实际请求，交付答复、索引和证据。交接人用同一批原件和输出运行 `python run.py --check`，无需作者的工作目录。自测可在空目录副本运行 `python -B check_order.py` 与 `python -B check_links.py`。更多建库参数见 [完整流程](FULL.md)。

## 从工单到最后一份文件

用 `p.expect(questions=问题编号列表, searches=精确查件编号列表, documents=需交索引的编号列表, restored=应恢复的输出相对路径列表, files={"index":"index.jsonl"})` 登记要求。各项可省略，空列表明确要求零项。请从原工单和登记取值。不要从交付结果反推要求。编号按实际交付类型给出，问题与查件用字符串。序列核对重数，单个查件内的排序另由查询重放检查。documents 只用于每个可索引登记件各有一个唯一摘要的清单。多登记共用字节时核对 inventory.json 的登记状态，再自定义映射。对解析失败或受限件明确保留缺口，不得默认为不存在。

- 按原合同输出列表用 p.rows("lookups", id="id", doc_ids="doc_ids")，字典用 p.found()。前驱关系来自获准登记项，在可证明的单一链上先排序，再保留命中成员。分叉、前驱缺失、跨系列等多件顺序无法证明时拒绝强排。
- 答复字典用 p.replies()，列表加 key="id"。按原合同拆分答案与引文时用 p.replies(evidence=None)，另用 p.export("evidence.csv","sources", question="qid", id="doc_id", version="version", path="path", line="line", quote="quote")。缺证元组引文默认作为背景。用字典可显式标 policy、against 等角色。若几类论断合并，给 statuses 逐题指定真实状态。
- 默认恢复到 recovered 下。Library(restore_root="restored") 可改目录，空串表示从输出根起算。只向原工单授权的位置复制。复制不能覆盖异件，输出表和恢复目标必须分开。保留 kb/recovery.json 原因、来源和目标核对证据。撤回前区分新建和复用，只移除摘要未变的本次新建副本。
- 引文从物理行或提取片段回查。长行跨片段时 pid 为空，passage_spans 逐段给出 pid、原文区间与片段区间，source_only_spans 单列只在原件出现的分隔空白。用原文和 source_span 核对整句，或逐个 --show 核实实际片段。字符区间从零起，右端不含。导出时保留实存位置和行号或完整的多段定位。
- expect 会检查已声明集合、映射表与导出路径，并检查常见 JSON 类型、必填项、枚举、数组大小和显式禁用的附加字段。只涵盖指定的简单结构。kb/check.json 列出核对范围和人工复核项。使用 p.rows、p.replies、p.found 原对象才能保留重放信息。逐项读回自写字段，确认文字、权限、证据含义及结论。需要保留部分结果时，单列缺失 ID 和原因，按合同写 partial，再检查实际交付子集。

finish 会先从原资料复建并检查交付文件，通过后才替换 result.json。同一工单再次用 Library.build 建库时，旧版已签收的结果会在工作目录以 previous-摘要.json 留底，输出先改为 partial。若旧结果曾被手工修改，请换空目录。要保留上次完整交付，请另存整个输出目录，单独的结果 JSON 不含附件。

## 小库交接

先读实际 case.json、task.md 和管理表。按原字段在工作区写本题脚本，直接生成指定成品。逐件标明权限、别名、版本依据、操作和缺口。同摘要只能认定字节相同。逐问列出检索范围、冲突与缺证，关键判断贴上原句并核对语境。

用 Python 3.9+ 将 small.py 所在目录加入脚本导入路径。只传获准读取的相对路径，用 `/` 分隔。先建与输入互不包含的空输出根目录。以下示例假设已获准从 a.txt 恢复文件，原文含唯一的“仅供参考”。

```python
from small import scan, find, restore, cite, verify

files = scan(src, ["a.txt", "old/a.txt"])
hits = find(files, sha)  # 工单指定的完整 SHA-256，返回全部匹配
op = restore(src, files, "a.txt", out, "fixed/a.txt", sha)
q = cite(src, files, "a.txt", "仅供参考")  # 重复时加 line=行号
report = verify(src, files, out, [("fixed/a.txt", sha)], [q])
```

示例成功时 op 的 status 为 copied，复跑为 kept，report 的 ok 为 True。实跑保存首次盘点、操作、引文和复核结果。交接时从成品重读索引和引文，对照任务核齐条目与摘要，向 verify 传入已核准的路径和原盘点。ok 只检查所传条目及来源变化，不判完整性或语义。

适合静态小文件，逐件读入内存，拒绝链接跳转。引文默认 UTF-8，行列从 1 起算，其他格式另核原页。异常、缺件、无权、冲突分别记录，保留现场，修正后换空目录复跑。同目录运行 `python -B -X utf8 small_test.py` 自测。

引文的 text 是传入的原句。按 LF 计行，按 Unicode 字符计列，换行前的 CR 保留，默认用 utf-8-sig 解码。每条需自行映射工单要求的文档编号、登记版本及其依据。明文接口按逐字出现检查，不能判定科学语义、单位或哪一版适用。重复的短语可用更长的连续引文消歧。如不能确认，不填推测的定位。

静态目录由调用者确定可信根。不要让其他程序在扫描、复制和核验间并发改写目录。verify 的 index 逐对传输出路径和预期摘要，不能把旧内存表当作重新读过的成品。非空检查至少要求核实一项文件或引文。检查不到的登记项、研究问题和遗漏证据仍应由调用者分别对照工单清点。回退前核实本次操作确有创建记录且交付件摘要未变。状态 kept 指复用原有文件，不能当作新增副本清除。

## 全文索引与复建
用途是接手一个混有旧版、备份、权限例外和残缺登记的资料目录，查清哪些文件可引用、如何定位原话、哪些问题需要补材料。适合小至中型、可逐项复核的项目档案。Agent 负责科学判断与合同转换。代码只在本地读文件、建库、复制获准副本、核实证据。

## 快速试用

Python 3.9 或更新版本，需标准库 sqlite3。解包后在本目录运行。无需联网、账户、模型服务或额外词表。Windows 可将 python 换成 uv run --offline --no-project python。PDF 分支优先使用环境提供的 Poppler pdftotext，可选用已装的 pypdf。两者都缺会记录 error，不会为 PDF 生成推测文本。

    python example.py --keep ./exercise

exercise 应为空或不存在。该命令生成教学资料、计划与草稿，先执行扫描、建库和有哈希约束的恢复，再完成问答与独立复验，最后运行反向测试并恢复干净结果。无需留文件时直接运行 python example.py。**以下均为教学示例**。输入包含目录登记、两份同字节 r2 记录、一份旧记录、传感器表与权限限制。示例原文如下。

    Sampling interval was 23 s.
    Log uses synchronized clocks.

    test,measurement,value
    T-8,sensor error,0.12 %

### 用短脚本适配真实字段

正式工单优先用 SKILL.md 中的 Python 流程。代码存放在 /app/work/job.py，运行 PYTHONPATH=/skills/weekly-skill python -B /app/work/job.py。下面是一段可直接接在教学命令之后运行的本地示例，在本目录执行。它复用刚才的教学材料和计划，生成含原始正文的定制索引、逐行引文表和自定义回答字段，并自动复验。

    from library import Library
    from run import load
    p = Library("exercise/input", "exercise/work2", "exercise/output2")
    p.rules = load("exercise/work/plan.json")
    p.claim("r", "现行记录每隔 23 s 取样。", {"path":"data/03-record.md", "line":3})
    p.claim("r", "传感器 T-8 误差为 0.12 %。", {"path":"data/05-sensor.csv", "line":2})
    p.claim("d", "未见校准温度。", status="missing", gap="需补校准记录。")
    p.build()
    index = p.export("docs.jsonl", "docs", key="doc_id", origin="path", digest="sha256", body="@text")
    refs = p.export("refs.csv", "sources", query="qid", file="path", n="line", verbatim="quote")
    p.finish(status="partial", answers=p.rows("claims", question="qid", fact="text", need="gap"),
             sources=refs, index=index)

登记与查询可用 p.register 和 p.ask 直接接 CSV、TSV、JSON 数组、JSONL 或 Python 字典列表。文件路径相对输入根目录。这些管理表默认标为 context。另有 p.read("路径") 可先加载嵌套表。用关键字将内部字段指向原始列，例如 p.register("entries.csv", path="name", id="code", sha256="digest", metadata=lambda r: {"year": r["date"][:4]})。映射时只保留显式列，字符串按键名读取，复合值用 lambda 返回。版本状态须按真实登记翻译。文件来源的管理记录按逻辑行编号提供人工核查线索。ID 不唯一时按实际路径引用。无额外映射时直接传符合计划格式的字典列表。

| p.rows 的表 | 常用内部字段 |
|---|---|
| docs | doc_id、registered_path、path、version、state、sha256、aliases、metadata。优先从已匹配登记中每摘要取一个实体。无登记时退回可检索 document 中的各摘要代表。未解析或未解决的登记见 register 和 files。 |
| files、register、recovery | 逐路径目录、摘要登记匹配和真实复制事件，对应 inventory.json 的 files、register 与 recovery.json。 |
| families、duplicates、issues | 同作品、同字节副本与冲突，对应 relations.json。 |
| queries、hits | 每个检索请求的完整记录，或逐命中增加 qid 与 rank。明文若有匹配行，提供 line、line_text 和 matching_lines。词面最佳行仅供导航。 |
| answers、claims、sources | 完整答案，或带 qid 和 number 的逐论断、逐引文记录。claims 中的 text 为论断，sources 中的 claim 为对应论断，quote 为原话。 |

p.rows("表名", 合同字段="内部字段") 可嵌入最终 JSON，p.export("文件名", "表名", ...) 支持 CSV、TSV、JSON 和 JSONL 并返回输出相对路径。输出列用点分路径取值，如 metadata.year、loc.lines.0。CSV 嵌套值保存为 JSON。明文 docs 专用选择器 @text 重新读取获准原件、核对摘要、移除 BOM，保留原始换行和全部空白。@text_bom 同时保留 BOM。@text_lf 去 BOM 并把 CRLF 和 CR 改为 LF。二进制和提取格式不拼接段落伪造原文。

逐行引用可用 (文档ID, 起行, 止行) 或 {"path":"登记路径或实体路径","line":3,"end_line":4}，闭区间，可省去止行。指定 quote 时还要在限定行内逐字唯一匹配。行号按 CR、LF 或 CRLF 计数。source_span 标注去 BOM 后、未经换行归一化的原文字符范围。跨段时按真实行号和 source_span 核对，overlapping_pids 仅导航。其他格式用 [pid,原文]。

p.finish 输出合同字段并独立复验。kb/delivery.json 记录投影字段和文件摘要。原样使用 p.rows 时可以从重建数据逐项对比。对手工变换过的普通列表、额外标量和手写文件，需自行设计语义和格式断言。结果文件变更会触发摘要告警。不同版本重新建库后应重新导出再 finish。

### JSON 命令行备选流程

使用不同的输入、工作和输出目录，三者不能嵌套。脚本可从任意当前目录用绝对路径调用。不带路径选项时分别使用 /input、/app/work、/app/output。

    python run.py --input exercise/input --work exercise/work --output exercise/output --scan
    python run.py --input exercise/input --work exercise/work --output exercise/output --rules exercise/work/plan.json
    python run.py --input exercise/input --work exercise/work --output exercise/output --rules exercise/work/plan.json --answers exercise/work/answers.json
    python run.py --input exercise/input --work exercise/work --output exercise/output --check

示例输出节选（已省略长哈希和其他字段）。

    {"text":"登记为现行的记录给出取样间隔 23 s。","status":"supported",
     "sources":[{"path":"data/03-record.md","version":"r2","loc":{"lines":[3,4]},
                 "quote":"Sampling interval was 23 s."}]}
    {"text":"在可读资料中未找到校准温度。","status":"missing","gap":"需补校准记录。"}

正式运行时先读 SKILL.md。第一次建库会保存带 _kb_pending 标记的部分结果。每次建库都传相同的完整计划，遗漏 --rules 会按空计划重建。第一次适配后脚本保留已有的最终 result.json，后续重建必须同步更新。--check 独立读取输出中保存的计划和草稿从原件复建，也可明确传入 --rules 和 --answers 对照本轮工作文件。

## 登记名称与正文提及

查找“别名所指的文档”和“正文提到了该名称的文档”可能得到两组文件。前者使用登记原值，后者看正文并逐条核对。具体演练可运行 `python check_alias.py`。

    p.register("register.csv", id="number", path="name", sha256="hash",
               family="series", version="edition",
               aliases=lambda r: r["keys"].split("|") if r["keys"] else [],
               supersedes=lambda r: [r["previous"]] if r["previous"] else [])
    p.alias("query1", "所查别名", sequence="newest")
    p.literal("query2", "所查别名")
    p.build()
    searches = p.rows("lookups", id="id", mode="mode", doc_ids="doc_ids")
    p.finish(status="partial", searches=searches)

别名逐字精确匹配，区分大小写。不改空白或标点。范围为已登记、已定位且可索引的实物。可加 paths、exclude、where 限定目录或元数据。文档导出可用 registered_aliases 取原始别名列表，aliases 还含导航用路径。同一实物多次登记时前者为 null，请核对 registrations。缺件及无法读取的条目请另看 inventory.json。不将空列表外推为全库缺失。

顺序默认为登记路径。newest 和 oldest 依靠同一组中明确的前驱登记路径，前驱指向同系列上一版。先核实 family 和行政依据。多件无法组成单一直链或 ID 重复时，保留候选和问题，阻止导出推断的次序。单件仅返回自身。

literal 对明文、CSV 和 TSV 的全文核对摘要、解码并查找逐字子串。这里的全文含表头、字段分隔符、换行，区分大小写。每条请求均重读范围内原件，适合小库。PDF 或 Office 提取的片段不能用作完整明文，此时需缩小范围或另列未完成项。用 ask 做相关性检索时，候选段可只包含部分词。lookups 仅包含 alias 和 literal 两类请求，mode 分别为 alias 和 body。把映射原样交给 finish 可在写结果前复核，再从源件重建。转成普通数组或自行组合时要自行检查结果。

## 输入与控制

| 输入 | 做法 |
|---|---|
| case.json、task.md、工单和原件 | 先核对授权、任务及原始 output_contract。--scan 只读 case.json 内容并列目录，生成 work/scan.json。根目录 case.json 和 task.md 默认仅算哈希。 |
| plan.json | UTF-8 JSON 对象。完整字段示例见 SKILL.md 和 example.py 的 fixture。只要有受限文件，先填 deny 再读材料。 |
| deny、expected | 数组，前者为相对路径、目录或通配式，后者为应有路径。大小写不敏感，优先考虑字面相等，也接受 fnmatch 匹配。自动识别部分明确的否定权限，无法代替人工解读权限表。 |
| files | 以相对路径为键。role 可选 document、context、control、deny。id、aliases、metadata 保留原标识和字段。family、state、version、supersedes、basis 记录有出处的版次关系。canonical 仅为同摘要首选。 |
| sha256、preferred_source、restore_to | 写在登记件的 files 项里。若给出授权登记的完整 SHA-256，按字节查实原件。路径缺件或摘要不符时，在获准实体中匹配。可指定首选实体。restore_to 触发实际恢复，路径相对 output/recovered。 |
| recover | 独立复制清单，元素含 from、to，可附 sha256。仅在获准且有需要时使用。拒绝路径越界、符号链接和覆盖异字节旧文件。 |
| questions | 以计划为准，缺省尝试顶层 questions、queries、searches。每项 id 和 text 必填，terms 可补跨语种同义词。k 默认 8。元数据 where 按值精确筛选。roles、paths、exclude、terms 都是数组。purpose 为 lookup 时仅检索。 |
| answers.json | 每个 ID 对应单条论断对象的数组。cite 为证据列表，元素可用 pid、[pid,逐字原话]、含 path 与 quote 的对象。指定 path 时原句必须唯一。支持按登记路径回到已核实的实体。详见 SKILL.md。 |

**缺件处理示例**。假设已从真实登记表读到变量 row。按该表真实列名转换，禁止自己给失踪文件编造哈希。示例中只有在工单要求实际恢复时才填 restore_to。

    plan["files"][row["path"]] = {
        "id": row["id"], "sha256": row["sha256"],
        "version": row["version"], "basis": row["authority"],
        "aliases": row["aliases"], "restore_to": row["path"]
    }

同摘要、多候选时优先原路径、可解析实体、显式首选及稳定路径排序。全候选、选定实体和缺口保存在 inventory.register。显式首选不能绕开权限和摘要要求。冲突 ID 或版次需查登记后处理。受限登记已知摘要会阻止同摘要内容进入索引。对于未声明的副本，读到字节计算摘要后才可能识别，禁止读取的每条路径必须预先排除。

### 管理记录、路径与同表补查

问题形如 {"id1":"问题正文"} 时，ask 会转为 id、text 两列。若每个值本身为对象，外层键写入 id。通常只检索正式登记文件。要同时查询管理表时，初始化把表路径放入 context，再调用 ask 时传 roles=["document","context"] 并省去 registered_only。管理记录只能证明登记与交接情况。受限依据用 use="policy"，缺证背景用 use="background"，前驱 supersedes 用登记路径数组。

register 的 prefix 可指定表中相对路径的基准目录。传 prefix="docs" 时，登记的 a.txt 在输入内按 docs/a.txt 查找。若需要交付相对该目录的实存路径，export 可用 source="@relative:docs"。找到的副本在该目录外时此映射报错，按合同处理后再导出。

表格行可能只命中表头。对进入前 k 的每张表，table_context 在原排序之外再列首行和未展示的高分匹配行，每表最多 3 个补充段，每问至多 12 个段。首行可能是注释，须逐条复核。正文命中列表及其截断标记保持原样，查询覆盖仍按 hits 核对。

### 按登记编号补查

运行 python check_reach.py。查询词只存在于正文，附件关系要回到管理记录。只要角色和路径允许，检索器会从前 k 条里取最多 12 个对应唯一内容的文档编号，查找同一授权范围内含完整编号的管理记录，优先展示包含多个相关编号的段落，最多补 6 段。仅做一次关联，不改变主列表。纯数字、过短或超过 64 字符的编号不自动扩展。编号出现在记录里只提供线索，需要继续核对原意。

kb/reach.json 逐题回看答案实际用过的支持段和反证段。保持当前分段、范围、检索词、候选数量和副本规则，比较直接累加词频与当前排序的前 k 命中。词频相同时按路径和 pid 排序。每问中同一摘要的同序段只计一次。没有可用参照的题跳过，跨段证据的定位精度受分段影响。补查单列，先同表后管理记录，仍缺的段列入 check_pids。可运行 python run.py --show 加对应 pid 回到原文。

这是事后检查。参照段由本次答复选取。它能说明交接人能否从首批候选重找到引文，无法估计全部相关段的召回率、科学结论可信度或相对基础 Agent 的得分。

### 错放的文件与逐题交付

运行 python check_switch.py 比较两份文件各归原位和新旧文件相互放反两种情况。摘要不符时，只有内容唯一对应到另一项获准的登记才会按该登记重新提取。当前路径的异常保留在 register 的 path_status，found_instead 记录其实际对应的登记项。两份文件都必须可读。没有唯一登记或权限不足时不按此方法回填。引用选文档 ID 与物理行、pid，或路径加 doc_id 或 sha256。只有路径时可能有两种解释，系统会拒绝。

要给其他程序交付答复，可把上方示例的 finish 两行替换成下列代码。它会按题合并论断，保留各题来源首次出现的次序，去掉投影后完全相同的引文。完整的逐论断对应关系仍在 kb/evidence.json。

    replies = p.replies(statuses={"r":"supported","d":"unknown"},
                        citations={"source":"path","line":"line","excerpt":"quote"})
    p.finish(status="partial", answers=replies, sources=refs, index=index)

默认返回以问题 ID 为键的对象，每个值含 status、answer、evidence。需要数组时另传 key="qid"，可用 answer="text"、status="state"、evidence="refs" 改字段名，sep="\n" 分隔论断。若来源包括 PDF 等非纯文本，优先用 loc 或省略 citations 保留完整来源。statuses 应覆盖所有实际答复的问题。不指定时要求每题内部状态一致。若合同需要限制和后续行动，请在论断文字中写明或保留完整 claims。把 replies 返回的对象原样传入 finish，转成普通列表、字典或自写格式会失去映射复验。复验核对原文与输出映射，科学含义和自选状态仍需执行者核准。

## 产物和回查

除 result.json 和 recovered/ 外，下表均相对 output/kb。无需生成 Office 文档。

| 文件 | 复核方法 |
|---|---|
| inventory.json | files 逐路径记录文件或目录、状态、相对来源、权限位、是否实际读入、格式、长度、解析器、SHA-256、版次和别名。hints 为启发式提取，未验证。register 保留登记摘要、路径状态、候选和决定。 |
| relations.json | 同字节副本、归一文本近似项、歧义别名、作品分组、版次差异和冲突。explicit_order 为假时仅比较两侧文本。增删按段落多重集计，另报次序变化并列少量样段。 |
| index.sqlite | files 存完整目录行，documents 按摘要保存登记代表及实际路径，aliases 存规范化别名与物理路径，passages 存正文段及位置，postings 为词到段落的倒排表。可单独交接。 |
| passages.jsonl、hits.json、review.md | 原文段、问题及检索范围、命中项与精简预览。预览会截断，不能用来代替精确原文。--show 后可列多个 pid。 |
| evidence.json | answers 按问题和论断返回证据。每条 sources 含物理路径、登记路径、ID、版本、状态、定位、原话、片段内字符范围和原件摘要。errors 记录拒绝原因，review 记录人工核查项。 |
| handover.md | brief.py 将逐句依据、反证、缺口、检索边界、登记与实存对照表汇成一页。核验时重新生成并逐字比较。恢复是否完成另查 recovery.json。 |
| rules.json、draft.json | 保存本次计划与原始草稿供复跑，正式提交结果只取核准后的内容。 |
| recovery.json、receipt.json、changes.jsonl | 真实复制及读回摘要、本轮索引表行数和逻辑摘要、产物哈希及逐轮变动。相同副本重跑记为 reused。 |
| check.json | 重建另一份索引，比对逻辑内容、原件提取、命中、回链、复制结果、标准答案以及声明的交付映射。其他自定义格式需独立对账。 |

只读查询示例，可将字符串换为实际别名。

    import sqlite3
    db = sqlite3.connect("file:exercise/output/kb/index.sqlite?mode=ro", uri=True)
    rows = db.execute("SELECT p.path,p.loc,p.text FROM aliases a JOIN passages p ON p.path=a.path WHERE a.alias=?", ("field 8",))
    print(list(rows))
    db.close()

每个 pid 由相对路径、原始 SHA-256 和顺序号派生。原件换版后旧 pid 自动作废。普通文本行号、CSV 逻辑行号、PDF 页码与页内行号、文档段落均从 1 开始。长段拆分的 char_offset 和 passage_span 使用从 0 开始的字符位置，范围右端不含。HTML 使用去标签后的行号。PPTX 和 XLSX 分别按内部 XML 部件及段落或行定位。引用是指定解析器抽取文本中的精确子串，复核时同时保留原件。

## 取舍和故障恢复

- 检索对英文词和中文相邻双字建倒排表，按 BM25、整词组与别名匹配及版本权重排序。默认旧版后置，先展示不同字节来源，保留同源后续段落。prefer_current=false 可平等比较历史版本，diverse=false 关闭来源分散，keep_copies=true 展示同摘要副本。摘要不同也可能来自同一研究，独立性需人工判断。
- 缺证要写核查过的范围、邻近命中为何不够、哪份资料能消除疑问。受限、缺件、无法判断与运行错误分开。只在明确可比时下结论，不以行政版本代替出版版本。脚本核实逐字对应与结构，Agent 负责条件、单位和语义。
- 明文支持 UTF-8、带字节序标记的 UTF-16 和部分 GB18030，含 Markdown、CSV、TSV、JSON、JSONL、HTML、XML、TeX 等。单文件和解压后的 Office 内容上限各 80 MiB。Office 只读主文档、幻灯片文字和工作表缓存值，不推测公式结果或图中数据。PDF 空白或扫描页列入 blank_or_scan_pages。需要时另行取得获准 OCR 文本并人工对照原页。无权限、不支持、损坏和空目录均留状态。
- 退出码 0 表示本次命令完成，建库仍可能是部分结果。--check 的 1 表示复核发现问题，2 表示路径、配置、依赖或程序异常。先查 errors 和 inventory.files[].remedy，再修改工作目录中的计划或草稿重跑。若索引损坏，用原件与保存的计划、草稿重建，再复验。更换权限或输入集时用新的输出目录，避免旧副本与旧审计记录混入。回退时丢弃本次派生目录，从先前获准的计划和原件重建。脚本不改动输入。
- 完成条件为所有原始问题和搜索 ID 已逐一对账，所有关键论断可回查或明确标记缺口，恢复目标存在且摘要匹配，合同要求的文件与字段通过逐项检查。检查通过仅覆盖记录在 check.json 的范围。受限或未完成项在最终结果中继续标明。

维护入口为 catalog.py（提取与权限）、retrieval.py（登记关联与检索）、evidence.py（回链）、run.py（编排与复验）。新增解析器或规则后重新运行 example.py 并检查负控。教学文案和代码均随作品提供，无外部资料依赖。

### 文献与数值复核

在本目录运行 python paper_identity.py 可复验文首标签提取和冲突处理。python check_table.py 演示同表补查、跨目录登记与按摘要匹配、表格路径映射以及计算检查。它故意注入错误，最后打印检查通过信息。两者均可离线执行。

paper_identity.py 从首部明确 DOI 标签提取候选，遇常见参考文献标题停止。多个冲突标签需要复核，不能用文件名或正文提到的 DOI 认定论文身份。检查结果在 inventory.json 的 doi_check 中，标签行号以首页抽取块组成的文本为准，引用请用精确的段落坐标。工具不联网验证身份。

若论断含有引文中未出现的数字，evidence.py 会在 review 中提示。年份和编号也可能触发，请核实版次、方向、量纲和对象。若有两个直接引用的数值，可在 claim 中给 calculation=["1.84","-","1.21","0.63"]。示例表示差值 0.63，应在正文写明单位。脚本核对两项操作数确在支持或冲突原文中、结果确在论断中、十进制单步四则运算准确。每项最多十二位整数、十位小数。四舍五入、单位换算和多步公式请用独立代码复算。数字相同也须检查含义。

## 历史快照

本页为当前版本。需要重放旧结果时请使用对应快照中的说明和全部文件。

[v1 · 基础建库与逐句引用](https://github.com/lunhui1124500398/pku-library-qa/tree/9e03a153bbc6bc2475205e43a481bd122b606049)　｜　[v2 · 逐行回链与表格补查](https://github.com/lunhui1124500398/pku-library-qa/tree/48809ec8abab318f3d5bcd71674fd7d8564fe162)　｜　[v3 · 错位文件恢复与答复复验](https://github.com/lunhui1124500398/pku-library-qa/tree/af47272b3fa681585d541aea9c0d299c9d77f6c0)　｜　[v4 · 检索回查与管理记录关联](https://github.com/lunhui1124500398/pku-library-qa/tree/6bb7542e93c0cacc442d3b3878adff30eea736bb)　｜　[v5 · 登记别名与正文分开核验](https://github.com/lunhui1124500398/pku-library-qa/tree/c7384616ebd796ef0e545d9db90540f060a1d7c2)　｜　[v6 · 按工单直接交付](https://github.com/lunhui1124500398/pku-library-qa/tree/80843f6abd71b13ed82195b5c0ee24194e093c7c)
