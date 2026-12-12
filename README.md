# 可复建的科研资料库与逐论断问答

版本 1.0。用途是接手一个混有旧版、备份、权限例外和残缺登记的资料目录，查清哪些文件可引用、如何定位原话、哪些问题需要补材料。适合小至中型、可逐项复核的项目档案。Agent 负责科学判断与合同转换。代码只在本地读文件、建库、复制获准副本、核实证据。

## 快速试用

Python 3.9 或更新版本，需标准库 sqlite3。解包后在本目录运行。无需联网、账户、模型服务或额外词表。Windows 可将 python 换成 uv run --offline --no-project python。PDF 分支优先使用环境提供的 Poppler pdftotext，可选用已装的 pypdf。两者都缺会记录 error，不会为 PDF 生成推测文本。

    python example.py --keep ./exercise

exercise 应为空或不存在。该命令生成教学资料、计划与草稿，先执行扫描、建库和有哈希约束的恢复，再完成问答与独立复验，最后运行反向测试并恢复干净结果。无需留文件时直接运行 python example.py。**以下均为教学示例**。输入包含目录登记、两份同字节 r2 记录、一份旧记录、传感器表与权限限制。示例原文如下。

    Sampling interval was 23 s.
    Log uses synchronized clocks.

    test,measurement,value
    T-8,sensor error,0.12 %

真实命令逐步复跑如下。使用不同的输入、工作和输出目录，三者不能嵌套。脚本可从任意当前目录用绝对路径调用。不带路径选项时分别使用 /input、/app/work、/app/output。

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

## 产物和回查

除 result.json 和 recovered/ 外，下表均相对 output/kb。无需生成 Office 文档。

| 文件 | 复核方法 |
|---|---|
| inventory.json | files 逐路径记录文件或目录、状态、相对来源、权限位、是否实际读入、格式、长度、解析器、SHA-256、版次和别名。hints 为启发式提取，未验证。register 保留登记摘要、路径状态、候选和决定。 |
| relations.json | 同字节副本、归一文本近似项、歧义别名、作品分组、版次差异和冲突。explicit_order 为假时仅比较两侧文本。增删按段落多重集计，另报次序变化并列少量样段。 |
| index.sqlite | files 存完整目录行，aliases 存规范化别名与物理路径，passages 存正文及位置，postings 为词到段落的倒排表。可单独交接。 |
| passages.jsonl、hits.json、review.md | 原文段、问题及检索范围、命中项与精简预览。预览会截断，不能用来代替精确原文。--show 后可列多个 pid。 |
| evidence.json | answers 按问题和论断返回证据。每条 sources 含物理路径、登记路径、ID、版本、状态、定位、原话、片段内字符范围和原件摘要。errors 记录拒绝原因，review 记录人工核查项。 |
| rules.json、draft.json | 保存本次计划与原始草稿供复跑，正式提交结果只取核准后的内容。 |
| recovery.json、receipt.json、changes.jsonl | 真实复制及读回摘要、本轮索引表行数和逻辑摘要、产物哈希及逐轮变动。相同副本重跑记为 reused。 |
| check.json | 重建另一份索引，比对逻辑内容、原件提取、命中、回链、复制结果与标准答案。自定义格式需独立对账。 |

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
