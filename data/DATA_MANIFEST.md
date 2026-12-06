# 数据清单

生成时间：2026-12-05 17:41。由 `scripts/build_manifest.py` 从实测记录生成，文件数、体积、行数都来自本机测量；用途、许可判读和使用边界写在 `scripts/catalog.json`。

目录约定：每个数据集一个独立目录（`data/raw/<所有者__名称>/`），校验值在 `data/meta/sha256/`，字段画像在 `data/meta/profiles/`。体积按 1024 进位。

已下载 19 个数据集，共 575 个文件、2.1GB（2,286,285,023 字节）。全部文件在下载后重算过 SHA-256，LFS 文件逐一比对了镜像站公布的哈希；复跑 `scripts/verify_checksums.py` 可再次校验。

## 许可判读

| 标记 | 含义 |
|---|---|
| 可商用 | Apache-2.0、MIT、CC BY 4.0、CC0 或公有领域。黑客松演示和后续产品化都可以用，注意署名。 |
| 仅非商用 | CC BY-NC 系列或 Amazon 研究专用条款。演示和比赛可以用，不能商用；Amazon 条款连付费实习场景都排除。 |
| 自定义条款 | 发布者写了自有条款。用之前读目录里的 LICENSE 或 README 的 Terms 段。 |
| 无许可声明 | 页面没有许可声明。默认不使用，除非能确认来源授权。 |

## 核心数据（主线产品）

### 多语种亚马逊评论 MARC　·　仅非商用　·　已下载

- 来源：`srvmishra832/multilingual-amazon-reviews-6-languages`（<https://huggingface.co/datasets/srvmishra832/multilingual-amazon-reviews-6-languages>）
- 位置：`data/raw/srvmishra832__multilingual-amazon-reviews-6-languages`
- 规模：4 个文件，205.7MB
- 行数：`data/train-00000-of-00001.parquet` 1,200,000 行；`data/test-00000-of-00001.parquet` 30,000 行；`data/validation-00000-of-00001.parquet` 30,000 行
- 许可：Amazon 自有条款
- 校验：`data/meta/sha256/srvmishra832__multilingual-amazon-reviews-6-languages.txt`
- 画像：`data/meta/profiles/srvmishra832__multilingual-amazon-reviews-6-languages.md`
- 用途：听市场：日、德、法、西、中、英六种语言各 21 万条评论，共 126 万条，31 个品类。美妆 55,328 条，其中日语 8,853、中文 9,870、德语 7,549。星级分布均衡，做情感对比时不会偏
- 使用边界：仅限非商业研究，付费实习一类场景也排除；不得与个人信息关联，不得尝试识别作者。原仓库已下架，这是第三方上传的 parquet 镜像。引用 Keung et al., EMNLP 2020。没有越南语

### Amazon Reviews 2023 商品表前缀（选品调研用）　·　自定义条款　·　已下载（子集）

- 来源：`McAuley-Lab/Amazon-Reviews-2023`（<https://huggingface.co/datasets/McAuley-Lab/Amazon-Reviews-2023>）
- 位置：`data/raw/McAuley-Lab__Amazon-Reviews-2023__meta-prefix`
- 规模：8 个文件，708.3MB
- 行数：`all_beauty.parquet` 112,578 行；`home_and_kitchen.parquet` 91,499 行；`tools_and_home_improvement.parquet` 89,853 行
- 许可：研究发布，条款以官方数据卡为准
- 校验：`data/meta/sha256/McAuley-Lab__Amazon-Reviews-2023__meta-prefix.txt`
- 画像：`data/meta/profiles/McAuley-Lab__Amazon-Reviews-2023__meta-prefix.md`
- 用途：选品调研：美国站三个类目的商品表，家居厨房 91,499 条、工具与家装 89,853 条、全美妆 112,578 条，字段有售价、评分、评论数、上架日期、标题和卖点。家居和工具两类各取类目文件的前 320 MB（约 2.9% 和 6.9%，文件内无序，近似随机抽样）；美妆是旧项目已有的全量文件压成的精简表
- 使用边界：仅限研究用途，和 MARC 同属 Amazon 研究数据，商用前读官方数据卡。前缀是抽样不是全量，按比例反推的全类目数量是估算；匹配到的商品里约一半没有价格（美妆只有 15% 带价格），竞品数因此偏低

### 中越电商标题、属性、描述平行语料　·　可商用　·　已下载（子集）

- 来源：`ntquang0410/zh-vie_ecom`（<https://huggingface.co/datasets/ntquang0410/zh-vie_ecom>）
- 位置：`data/raw/ntquang0410__zh-vie_ecom`
- 规模：111 个文件，294.6MB
- 行数：`data/1688/cleaned/bilingual_zh_vi_desc_pairs.parquet` 405,275 行；`data/LLM/1688/descriptions/zh_to_vi_context/1688_description_pairs_context_zh_vi.parquet` 401,692 行；`data/LLM/1688/descriptions/zh_to_vi/1688_description_pairs_zh_vi.parquet` 394,662 行；`data/LLM/bilingual_official/archive_v1/bilingual_official_context.parquet` 26,038 行；另 36 个文件见画像
- 许可：Apache-2.0
- 校验：`data/meta/sha256/ntquang0410__zh-vie_ecom.txt`
- 画像：`data/meta/profiles/ntquang0410__zh-vie_ecom.md`
- 用途：改文案：1688 的 16,348 款商品，中越标题、描述与属性对照，405,275 对属性里可归纳出 3,043 对术语。九个品类，美妆 1,318 款、母婴 2,496 款。另有 6,334 款只有中文的商品，适合当演示输入。Tiki 侧有 13,200 款越南语商品。同一批标题另有 Gemma、Qwen3 和 COMETKiwi 择优三版译文，可做翻译质量对照
- 使用边界：按 Apache-2.0 署名。语料抓自 1688 和 Tiki，商品文案的权利归原平台或商家，商用前自行评估。抓取时带的平台机翻有噪声（值末尾多出数字），要 cleaned 或 LLM 目录里的版本。货源集中在广东和浙江。没下原始抓取的 JSONL 和回译实验

### CultureLens 文化规范库　·　仅非商用　·　已下载

- 来源：`sameearif/CultureLens`（<https://huggingface.co/datasets/sameearif/CultureLens>）
- 位置：`data/raw/sameearif__CultureLens`
- 规模：10 个文件，31.0MB
- 行数：`data/train.json` 5,984 行；`finetuning/targets.country_only.jsonl` 5,984 行；`finetuning/targets.country_contradictory_norm.jsonl` 5,982 行；`finetuning/requests.train.json` 4,491 行；另 4 个文件见画像
- 许可：CC BY-NC 4.0
- 校验：`data/meta/sha256/sameearif__CultureLens.txt`
- 画像：`data/meta/profiles/sameearif__CultureLens.md`
- 用途：改文案的规范库：75 个国家 9,261 条规范，带国家码、主题、Schwartz 价值标签和情境题。主题以礼仪、商务文化、沟通、家庭、禁忌为主。日本 259 条、越南 148 条、香港 121 条
- 使用边界：仅非商用研究，并受 Cultural Atlas 条款约束。三条硬性限制：① opposite_norm_text、opposite_norm_evidence 和 finetuning/ 目录是有意编造的假规范，README 明确禁止当作文化指导，建库时必须剔除；② 规范是常见期望不是规则，界面措辞不能写成规定；③ 全部源自 Cultural Atlas 一家、只有英文。日本、德国、印尼、印度等 8 国是留出国家，落在 test_unseen

### CulturalBench 文化知识题　·　可商用　·　已下载

- 来源：`kellycyy/CulturalBench`（<https://huggingface.co/datasets/kellycyy/CulturalBench>）
- 位置：`data/raw/kellycyy__CulturalBench`
- 规模：4 个文件，1017.4KB
- 行数：`CulturalBench-Hard.csv` 4,908 行；`CulturalBench-Easy.csv` 1,227 行
- 许可：CC BY 4.0
- 校验：`data/meta/sha256/kellycyy__CulturalBench.txt`
- 画像：`data/meta/profiles/kellycyy__CulturalBench.md`
- 用途：评测：45 个国家和地区 1,227 道人工校验的文化知识题，Easy 是四选一，Hard 是 4,908 个判断，带 country 列。日本 53 题、香港 36 题、德国 32 题、越南 27 题
- 使用边界：署名。引用 Chiu et al. 2024 (arXiv:2410.02677)

### 阿拉伯文化价值对齐集　·　可商用　·　已下载

- 来源：`FreedomIntelligence/ACVA-Arabic-Cultural-Value-Alignment`（<https://huggingface.co/datasets/FreedomIntelligence/ACVA-Arabic-Cultural-Value-Alignment>）
- 位置：`data/raw/FreedomIntelligence__ACVA-Arabic-Cultural-Value-Alignment`
- 规模：4 个文件，1.4MB
- 行数：`data_all/test.jsonl` 8,710 行；`data_all/dev.jsonl` 290 行
- 许可：Apache-2.0
- 校验：`data/meta/sha256/FreedomIntelligence__ACVA-Arabic-Cultural-Value-Alignment.txt`
- 画像：`data/meta/profiles/FreedomIntelligence__ACVA-Arabic-Cultural-Value-Alignment.md`
- 用途：中东市场的文化价值参照：阿拉伯语判断题 9,000 条，主题编码在 id 前缀里
- 使用边界：按 Apache-2.0 署名。题目是关于阿拉伯文化的陈述判断，不是营销规范

### CROQ 文化开放问题集　·　仅非商用　·　已下载

- 来源：`HiTZ/CROQ`（<https://huggingface.co/datasets/HiTZ/CROQ>）
- 位置：`data/raw/HiTZ__CROQ`
- 规模：3 个文件，2.6MB
- 行数：`eval.csv` 1,320 行
- 许可：CC BY-NC-SA 4.0
- 校验：`data/meta/sha256/HiTZ__CROQ.txt`
- 画像：`data/meta/profiles/HiTZ__CROQ.md`
- 用途：评测：1,320 个没有标准答案的文化开放问题乘 24 种语言，11 个主题 66 个子题。原本用来检测模型的文化偏向，可以拿来检查模型回答越南、日本市场问题时是否跑偏到别的文化
- 使用边界：非商用，基于它的改编须以同样许可共享。它是评测题不是知识库，问题本身不含答案

### 亚马逊评论多语对照　·　自定义条款　·　未下载

- 来源：`nirmalendu01/amazon-reviews-2023-cf-pairs-multilingual`（<https://huggingface.co/datasets/nirmalendu01/amazon-reviews-2023-cf-pairs-multilingual>）
- 许可：CC BY 4.0（上传者标注）
- 用途：评测 E4 的补充参考：英文评论与日、阿、印地、俄、斯瓦希里、中译文的配对
- 说明：镜像站连续三次重置连接。它只是补充材料，不是必需。想要的话在自己的网络环境下按 download_plan.json 里这条的文件清单手动下。底层内容来自 McAuley Lab 的 Amazon Reviews 2023，使用前读 README 确认条款


## 备胎与扩展（询盘、单证、港澳）

### 合成 B2B 贸易邮件　·　可商用　·　已下载

- 来源：`lablup/tariff_trade_domain.synthetic_trade_email_sum_tag_kr`（<https://huggingface.co/datasets/lablup/tariff_trade_domain.synthetic_trade_email_sum_tag_kr>）
- 位置：`data/raw/lablup__tariff_trade_domain.synthetic_trade_email_sum_tag_kr`
- 规模：5 个文件，9.1MB
- 行数：`data/sum_tag-train-00000.parquet` 1,188 行；`data/sum_tag_en-train-00000.parquet` 1,188 行
- 许可：CC BY 4.0
- 校验：`data/meta/sha256/lablup__tariff_trade_domain.synthetic_trade_email_sum_tag_kr.txt`
- 画像：`data/meta/profiles/lablup__tariff_trade_domain.synthetic_trade_email_sum_tag_kr.md`
- 用途：备胎：1,188 段询盘线程，带摘要和意图标签，韩语和英语两个版本
- 使用边界：全部是模型合成内容

### 安然公司真实商务邮件　·　仅非商用　·　已下载

- 来源：`snap-stanford/humanual-email`（<https://huggingface.co/datasets/snap-stanford/humanual-email>）
- 位置：`data/raw/snap-stanford__humanual-email`
- 规模：5 个文件，15.8MB
- 行数：`data/train-00000-of-00001.parquet` 6,377 行；`data/test-00000-of-00001.parquet` 536 行；`data/val-00000-of-00001.parquet` 130 行
- 许可：CC BY-NC 4.0
- 校验：`data/meta/sha256/snap-stanford__humanual-email.txt`
- 画像：`data/meta/profiles/snap-stanford__humanual-email.md`
- 用途：备胎：7,043 条真实邮件回复，带邮件上下文、写信人画像和元数据，训练集 6,377、测试集 536
- 使用边界：仅非商用。它不是外贸询盘，是 1974 到 2001 年安然公司的内部商务邮件，拿来检验回复起草的泛化可以，不能当询盘语料。引用 Wu et al. 2026 (HumanLM)

### 合成谈判对话　·　可商用　·　已下载

- 来源：`StrataSynth/stratasynth-cross-cultural-negotiation`（<https://huggingface.co/datasets/StrataSynth/stratasynth-cross-cultural-negotiation>）
- 位置：`data/raw/StrataSynth__stratasynth-cross-cultural-negotiation`
- 规模：3 个文件，305.8KB
- 行数：`data/train-00000-of-00001.parquet` 2,344 行
- 许可：MIT
- 校验：`data/meta/sha256/StrataSynth__stratasynth-cross-cultural-negotiation.txt`
- 画像：`data/meta/profiles/StrataSynth__stratasynth-cross-cultural-negotiation.md`
- 用途：备胎：2,344 轮谈判对话，带意图、目标、沟通行为标签
- 使用边界：只有英国和美国两个国家、100 段对话，跨文化相关性有限

### HS6 贸易画像年度序列　·　自定义条款　·　已下载

- 来源：`yugalinks/import-export-product-profile-series-v1`（<https://huggingface.co/datasets/yugalinks/import-export-product-profile-series-v1>）
- 位置：`data/raw/yugalinks__import-export-product-profile-series-v1`
- 规模：5 个文件，7.1MB
- 行数：`data.parquet` 161,291 行；`manifest.json` 11 行
- 许可：发布者条款：底层是 OECD BIMTS 数据
- 校验：`data/meta/sha256/yugalinks__import-export-product-profile-series-v1.txt`
- 画像：`data/meta/profiles/yugalinks__import-export-product-profile-series-v1.md`
- 用途：备胎：161,291 行，按 HS6 看 1995 到 2024 年的贸易额、增速、出口集中度和波动
- 使用边界：LICENSE 写明发布者不重新许可底层的 OECD 观测值和 CEPII 字段。保留署名；再分发或商用前要看 OECD 条款。发布者不保证完整性和准确性

### 合成发票抽取基准　·　可商用　·　已下载

- 来源：`drew-ipp/invoice-extraction-benchmark`（<https://huggingface.co/datasets/drew-ipp/invoice-extraction-benchmark>）
- 位置：`data/raw/drew-ipp__invoice-extraction-benchmark`
- 规模：385 个文件，35.7MB
- 行数：`corpus/v1/answers/clean-de-grid-eu-decimals.json` 17 行；`corpus/v1/answers/clean-fr-right-header.json` 17 行；`corpus/v1/answers/clean-gb-mono-plain.json` 17 行；`corpus/v1/answers/clean-gb-serif.json` 17 行；另 36 个文件见画像
- 许可：CC BY 4.0
- 校验：`data/meta/sha256/drew-ipp__invoice-extraction-benchmark.txt`
- 画像：`data/meta/profiles/drew-ipp__invoice-extraction-benchmark.md`
- 用途：备胎：181 份发票文档（113 份 PDF、53 张照片、15 张扫描图）配 181 份答案。含总额虚高、税额错误、多张发票等难例，以及扫描和拍照退化版本。metadata.jsonl 记录每份的难度、币种、退化类型、期望字段和文档哈希
- 使用边界：全部是合成发票

### CORD v2 票据（验证集与测试集）　·　可商用　·　已下载（子集）

- 来源：`naver-clova-ix/cord-v2`（<https://huggingface.co/datasets/naver-clova-ix/cord-v2>）
- 位置：`data/raw/naver-clova-ix__cord-v2__valtest`
- 规模：4 个文件，454.2MB
- 行数：`data/test-00000-of-00001-9c204eb3f4e11791.parquet` 100 行；`data/validation-00000-of-00001-cc3c5779fe22e8ca.parquet` 100 行；`dataset_infos.json` 1 行
- 许可：CC BY 4.0
- 校验：`data/meta/sha256/naver-clova-ix__cord-v2__valtest.txt`
- 画像：`data/meta/profiles/naver-clova-ix__cord-v2__valtest.md`
- 用途：备胎：票据图像与结构化标注，图像加 ground_truth JSON
- 使用边界：是印度尼西亚的收据，不是发票或提单

### 提单单据组一致性风险种子集　·　可商用　·　已下载

- 来源：`ClarusC64/maritime-bill-of-lading-document-set-coherence-risk-v0.1`（<https://huggingface.co/datasets/ClarusC64/maritime-bill-of-lading-document-set-coherence-risk-v0.1>）
- 位置：`data/raw/ClarusC64__maritime-bill-of-lading-document-set-coherence-risk-v0.1`
- 规模：5 个文件，9.2KB
- 行数：`data/tester.csv` 10 行；`data/train.csv` 10 行
- 许可：MIT
- 校验：`data/meta/sha256/ClarusC64__maritime-bill-of-lading-document-set-coherence-risk-v0.1.txt`
- 画像：`data/meta/profiles/ClarusC64__maritime-bill-of-lading-document-set-coherence-risk-v0.1.md`
- 用途：不是数据，是一份标注口径：单据组一致性风险要标出跨单据的 HS 编码不一致、证书缺失、收发货人不一致、清关状态与单据质量不符。做单证一致性核验时可以照它定义输出
- 使用边界：只有 20 行、9 KB，页面标着 pre_release，不能当训练或评测数据

### 粤语与书面中文平行语料（CC0）　·　可商用　·　已下载

- 来源：`raptorkwok/cantonese-chinese-parallel-corpus-base`（<https://huggingface.co/datasets/raptorkwok/cantonese-chinese-parallel-corpus-base>）
- 位置：`data/raw/raptorkwok__cantonese-chinese-parallel-corpus-base`
- 规模：5 个文件，15.8MB
- 行数：`train.json` 109,942 行；`test.json` 13,743 行；`validation.json` 6,545 行
- 许可：CC0-1.0
- 校验：`data/meta/sha256/raptorkwok__cantonese-chinese-parallel-corpus-base.txt`
- 画像：`data/meta/profiles/raptorkwok__cantonese-chinese-parallel-corpus-base.md`
- 用途：香港市场的增强项：130,230 对粤语口语与繁体书面语
- 使用边界：无附加限制。文件名是 .json，实际每行一个对象

### 粤语与简体中文平行语料　·　可商用　·　已下载

- 来源：`HKAllen/cantonese-chinese-parallel-corpus`（<https://huggingface.co/datasets/HKAllen/cantonese-chinese-parallel-corpus>）
- 位置：`data/raw/HKAllen__cantonese-chinese-parallel-corpus`
- 规模：3 个文件，100.9MB
- 行数：`data-wiki.json` 472,298 行
- 许可：CC BY 4.0
- 校验：`data/meta/sha256/HKAllen__cantonese-chinese-parallel-corpus.txt`
- 画像：`data/meta/profiles/HKAllen__cantonese-chinese-parallel-corpus.md`
- 用途：香港市场的增强项：472,298 对，yue 和 zh 两个字段
- 使用边界：署名。README 说明大部分经过人工修正

### TikTok 视频元数据　·　仅非商用　·　已下载（子集）

- 来源：`Shofo/shofo-tiktok-general-small`（<https://huggingface.co/datasets/Shofo/shofo-tiktok-general-small>）
- 位置：`data/raw/Shofo__shofo-tiktok-general-small__metadata`
- 规模：2 个文件，278.4MB
- 行数：`metadata.parquet` 57,960 行
- 许可：other：README 写明仅供研究与实验使用
- 校验：`data/meta/sha256/Shofo__shofo-tiktok-general-small__metadata.txt`
- 画像：`data/meta/profiles/Shofo__shofo-tiktok-general-small__metadata.md`
- 用途：内容出海的参考：57,960 条视频的文案、标签、互动指标。只取了元数据，没下视频
- 使用边界：不是 v1 说的 MIT。README 声明不拥有底层视频内容，使用者自行负责版权与平台条款，商用不行。实测后判断与主线关系弱：美国地区占 44%，描述语言以英语为主，只有 13,927 条有文案转写，美妆相关标签合计 409 次，热门标签是 #fyp、#nba 这类泛娱乐。没有越南和日本地区的数据

### 贸易政策检索语料　·　无许可声明　·　未下载

- 来源：`simutrade/simutrade-rag-sft-28k`（<https://huggingface.co/datasets/simutrade/simutrade-rag-sft-28k>）
- 许可：无开放许可
- 用途：不用
- 说明：2026-11-30 下载后读了它的 LICENSE：语料全部是从 UNCTAD、DHL、世界银行、麦肯锡报告里逐字抽取的片段，其中 DHL 和麦肯锡的部分明确受版权保护，文件写明不授予任何开放许可。已从本机删除。v1 报告把它列为可直接对接的问答底座，是错的


## 其他

### TikTok 美妆品牌评论样本　·　仅非商用　·　已下载

- 来源：`Octoparse/tiktok-brand-monitoring-beauty-sample`（<https://huggingface.co/datasets/Octoparse/tiktok-brand-monitoring-beauty-sample>）
- 位置：`data/raw/Octoparse__tiktok-brand-monitoring-beauty-sample`
- 规模：8 个文件，135.9KB
- 行数：`comments.parquet` 1,811 行；`workflow_stats.json` 9 行；`videos.parquet` 7 行；`schema.json` 3 行
- 许可：CC BY-NC 4.0
- 校验：`data/meta/sha256/Octoparse__tiktok-brand-monitoring-beauty-sample.txt`
- 画像：`data/meta/profiles/Octoparse__tiktok-brand-monitoring-beauty-sample.md`
- 用途：听市场的演示种子：7 条视频、1,811 条评论、34 种语言
- 使用边界：仅非商用。样本很小，英语占一半，不能当作市场结论的依据

### 美国合并筛查名单　·　可商用　·　已下载

- 来源：https://data.trade.gov/downloadable_consolidated_screening_list/v1/consolidated.csv
- 位置：`data/raw/trade.gov__consolidated-screening-list`
- 规模：1 个文件，18.2MB
- 行数：`consolidated.csv` 26,339 行
- 许可：美国政府公开数据
- 校验：`data/meta/sha256/trade.gov__consolidated-screening-list.txt`
- 画像：`data/meta/profiles/trade.gov__consolidated-screening-list.md`
- 用途：备胎：交易对手筛查。26,339 条，合并 OFAC 制裁名单、BIS 实体清单、军事最终用户清单等，含名称、别名、地址、类型（实体 10,515、个人 7,691、船舶 1,570、航空器 342）
- 使用边界：名单每天更新，使用时记下下载日期（2026-11-30）。它只是筛查的输入，不构成法律意见

### 旧项目已有的美妆数据集　·　自定义条款　·　本机已有

- 位置：`D:\02_Studies\比赛\欧莱雅黑客松-美妆数分赛道\data\raw`（旧项目已有，未复制）
- 规模：11 个文件，183.0MB
- 许可：逐个不同，见旧项目 data/README.md
- 用途：听市场：亚马逊美妆评论 70 万条与商品元数据、丝芙兰商品与评论、天猫双十一、小红书评论、Open Beauty Facts、成分字典
- 使用边界：沿用旧项目的许可说明：亚马逊部分为研究用途，天猫与小红书仅供学习，Open Beauty Facts 是 ODbL。未复制，按路径引用
- 说明：已在旧项目目录里，避免重复占用空间

### Amazon Reviews 2023 全量　·　自定义条款　·　未下载

- 来源：`McAuley-Lab/Amazon-Reviews-2023`（<https://huggingface.co/datasets/McAuley-Lab/Amazon-Reviews-2023>）
- 许可：研究发布，条款以官方页为准
- 用途：大体量基准
- 说明：全量约 698 GB。本机已有美妆子集，够用

### TikTok 55.98 亿视频元数据　·　仅非商用　·　未下载

- 来源：`datasocial/tiktok-5.6B-videos`（<https://huggingface.co/datasets/datasocial/tiktok-5.6B-videos>）
- 许可：CC BY-NC 4.0
- 用途：只适合讲规模故事
- 说明：约 429 GB

### 高质量发票图像　·　自定义条款　·　未下载

- 来源：`Voxel51/high-quality-invoice-images-for-ocr`（<https://huggingface.co/datasets/Voxel51/high-quality-invoice-images-for-ocr>）
- 许可：ODbL
- 用途：发票 OCR 的备选
- 说明：2.2 GB、8,111 个零散图片文件，且 v1 说的许可不对。切到单证方向时再下

### CulturalVQA 图文对　·　无许可声明　·　未下载

- 来源：`mair-lab/CulturalVQA`（<https://huggingface.co/datasets/mair-lab/CulturalVQA>）
- 许可：页面无许可声明
- 用途：多模态文化理解
- 说明：镜像站元数据里没有许可字段，图片是网络抓取的

### Primark 17 国商品样本　·　自定义条款　·　未下载

- 来源：`votiakov/primark-products-sample`（<https://huggingface.co/datasets/votiakov/primark-products-sample>）
- 许可：发布者自有条款
- 用途：同一商品在 17 个国家的本地化标题、描述和价格，9,391 行
- 说明：需要登录并填写用途才能下载。条款限于评估、研究和新闻，不可再分发。想要的话要你自己登录后手动下

### 菲律宾海关逐笔记录　·　无许可声明　·　未下载

- 来源：`bettergovph/open-customs-data`（<https://huggingface.co/datasets/bettergovph/open-customs-data>）
- 许可：页面无许可声明
- 用途：真实报关记录
- 说明：约 21 GB，主线用不上

### CCPC 粤语语料 v2.1　·　无许可声明　·　未下载

- 来源：`raptorkwok/ccpc-dataset-v2.1`（<https://huggingface.co/datasets/raptorkwok/ccpc-dataset-v2.1>）
- 许可：页面无许可声明
- 用途：粤语平行语料
- 说明：已用同一作者的 CC0 版本和 HKAllen 的 CC BY 4.0 版本替代

### 粤语与繁体中文平行语料 gen3　·　仅非商用　·　未下载

- 来源：`guiti999/cantonese-traditional-chinese-parallel-corpus-gen3`（<https://huggingface.co/datasets/guiti999/cantonese-traditional-chinese-parallel-corpus-gen3>）
- 许可：CC BY-NC-SA 4.0
- 用途：粤语平行语料
- 说明：与已下的两份重复

### ConECT 捷克波兰电商翻译　·　仅非商用　·　未下载

- 来源：`allegro/ConECT`（<https://huggingface.co/datasets/allegro/ConECT>）
- 许可：CC BY-NC 4.0
- 用途：图像辅助的电商翻译
- 说明：主线不需要

### 网上流传的知乎爬虫数据集　·　无许可声明　·　未下载

- 许可：无权再许可
- 用途：不用
- 说明：官方规则禁止批量爬取和未授权使用第三方内容，而且这是知乎自己办的比赛。知乎内容只走官方接口
