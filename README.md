# GalRAG

> 基于多源 RAG 知识库的 Galgame 问答引擎

从 Wikipedia、Bangumi、Bilibili、豆瓣、GameFAQs、萌娘百科等 6 个源抓取知识，构建本地 FTS5 全文索引，通过 DeepSeek API 自动生成 Galgame 问答题目。

纯 Python 标准库实现，零第三方依赖。

## 项目结构

```
galrag-engine/
├── quiz_app/                 # 出题引擎核心包
│   ├── config.py             # 配置加载（pipeline_config.json）
│   ├── db.py                 # SQLite FTS5 数据库操作
│   ├── filter.py             # 游戏筛选（标签过滤、热度排序、拔作惩罚）
│   ├── allocate.py           # IPF 迭代比例拟合题目分配
│   ├── build.py              # 多源抓取 + FTS5 索引构建
│   ├── pipeline.py           # 生产-消费流水线编排
│   ├── generate.py           # RAG 出题（DeepSeek API）
│   ├── review.py             # 题目审查 + 评分
│   ├── cli.py                # 命令行入口
│   └── sources/              # 信息源插件（工厂模式）
│       ├── base.py           # SourcePlugin 抽象基类
│       ├── _utils.py         # 共享工具
│       ├── wikipedia.py      # Wikipedia 源
│       ├── bangumi.py        # Bangumi 源
│       ├── bilibili.py       # Bilibili 源
│       ├── douban.py         # 豆瓣 源
│       ├── gamefaqs.py       # GameFAQs 源
│       └── moegirl.py        # 萌娘百科 源
├── requirements.txt
└── README.md
```

## 管线工作流

```
pipeline_config.json
        │
        ▼
┌───────────────────┐
│  filter            │  ← python -m quiz_app.cli filter
│  筛选合格游戏       │  从 Bangumi dump 扫描 → 标签过滤 → 热度排序
│  → all_qualifying  │  → 拔作惩罚 → 黑名单排除 → Top N 截断
│    _games.json     │
└────────┬──────────┘
         │
         ▼
┌───────────────────┐
│  allocate          │  ← python -m quiz_app.cli allocate
│  IPF 题目分配       │  热度幂次变换 → 迭代比例拟合 → 上下限截断
│  → allocation.json │
└────────┬──────────┘
         │
    ┌────┴────┐
    ▼         ▼
┌─────────┐ ┌──────────────────────────────────┐
│  build  │ │  pipeline (流水线)                │
│  串行构建│ │  ← python -m quiz_app.cli pipeline│
│  → db   │ │  爬虫池(4线程) + 出题池(12线程)   │
└────┬────┘ │  边建边出，构建完立刻投喂出题       │
     │      │  → multi_rag.db + *_multi_rag.json│
     │      └───────────────┬──────────────────┘
     │                      │
     └──────────┬───────────┘
                ▼
┌───────────────────┐
│  generate (独立)   │  ← python -m quiz_app.cli generate
│  RAG 出题          │  检索 → 上下文组装 → DeepSeek API → JSON 题目
│  → *_multi_rag.json│  适合单部已构建游戏
└────────┬──────────┘
         │
         ▼
┌───────────────────┐
│  review            │  ← python -m quiz_app.cli review
│  题目审查 + 综合评分 │  多维度审查 → 整体打分(0-10)
│  → *_reviewed.json │
└───────────────────┘
```

### 并发模型

| 命令 | 并发级别 | 配置键 | 说明 |
|------|:--------:|--------|------|
| `filter` | 无 | — | IO 密集扫描，无需并发 |
| `allocate` | 无 | — | 纯计算，瞬间完成 |
| `build` | 游戏级 | `max_workers` | N 部游戏同时构建（SQLite 写操作加锁序列化） |
| `generate` (API批量) | 游戏级 | `max_workers` | N 部游戏同时调 DeepSeek |
| `pipeline` | 双池 | `crawl_workers` / `max_workers` | 爬虫池 + 出题池，生产-消费队列解耦 |
| `review` | 题目级 | `review_workers` | N 道题并行审查 |

## 环境配置

### API Key

使用 DeepSeek API 出题，需要设置环境变量：

```bash
export PIPELINE_API_KEY=sk-xxxxxxxxxxxxxxxx
```

所有组件通过 `os.environ.get("PIPELINE_API_KEY")` 读取，不硬编码。

### 数据目录

```bash
export QUIZ_DATA_DIR=./data
```

目录下需包含 `pipeline_config.json` 和 Bangumi dump 文件。

### Bangumi Dump

`filter` 命令和 Bangumi 源依赖 Bangumi 数据库文件。你需要从 [bgm.tv](https://bgm.tv) 获取 `subject.jsonlines` 数据，并在 `pipeline_config.json` 中配置路径：

```json
{
  "filter": {
    "subject_path": "/path/to/your/subject.jsonlines"
  },
  "sources": {
    "bangumi": {
      "enabled": true,
      "local_path": "/path/to/your/subject.jsonlines",
      "char_budget": 5000
    }
  }
}
```

## 快速开始

```bash
# 1. 设置 API Key
export PIPELINE_API_KEY=sk-xxxxxxxxxxxxxxxx
export QUIZ_DATA_DIR=./data

# 2. 完整流水线：filter → allocate → build → generate
python -m quiz_app.cli pipeline --limit 10

# 或分步执行：
python -m quiz_app.cli filter                # 筛选合格游戏
python -m quiz_app.cli allocate              # IPF 题目分配
python -m quiz_app.cli build --limit 10      # 构建索引（需先准备好 data/pipeline_config.json）
python -m quiz_app.cli generate "CLANNAD"    # 出题
```

## 游戏筛选配置

`pipeline_config.json` 的 `filter` 段控制筛选逻辑：

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `subject_path` | `"./bgm_dump/subject.jsonlines"` | Bangumi dump 文件路径 |
| `type` | 4 | Bangumi 条目类型（4=游戏） |
| `required_tags` | `["galgame"]` | 必须包含的标签 |
| `adv_avg_vn_tags` | `["adv","avg","vn"]` | 至少含一个的类型标签 |
| `min_votes` | 400 | 最低评分人数 |
| `top_n` | 300 | 最终截取数量 |
| `sort_by` | `"heat"` | 排序方式（`"heat"` / `"rank"`） |

### 热度公式

```
heat = (score + bonus) × popularity × rank_boost

bonus = bonus_multiplier × max(0, score - bonus_threshold)
popularity = pop_fav_weight × √(fav / max_fav) + pop_vote_weight × √(votes / max_votes)
rank_boost = 1 + rank_boost_multiplier × log₁₀(rank_boost_threshold / rank)
```

### 拔作惩罚（nukige_penalty）

对带"拔作"标签的游戏自动降权，同时保护剧情质量高的拔作：

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `penalty_factor` | 0.75 | 惩罚倍率（heat × 0.75） |
| `score_threshold` | 7.5 | 评分 ≥ 此值免惩罚 |
| `votes_threshold` | 2000 | 投票数 ≥ 此值免惩罚 |
| `quality_tags` | 见源码 | 含此标签免惩罚 |

## 题目分配（IPF）

`allocation` 段使用**迭代比例拟合**算法：

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `alpha` | 1.5 | 热度幂次变换指数（越大头部越集中） |
| `min_questions` | 2 | 单部保底题数 |
| `max_questions` | 15 | 单部上限题数 |
| `total_target` | 1500 | 总题数目标 |

## 信息源架构

采用**工厂模式**插件架构，每个源是 `sources/` 下的独立文件，继承 `SourcePlugin` 基类。

```
SourceRegistry
     │
     ├── Wikipedia  ─── 按章节切分，跳过短片段
     ├── Bangumi    ─── 本地 JSON dump 提取标签和评分
     ├── Bilibili   ─── 标题黑白名单 + AI 内容分析过滤
     ├── Douban     ─── Useful 排序取 Top 1 评测
     ├── GameFAQs   ─── 多轮尝试搜索英文名/日文名
     └── Moegirl    ─── 萌娘百科条目
```

### 新增一个信息源

只需 3 步：

1. 在 `sources/` 下新建文件，继承 `SourcePlugin` 实现 `fetch()` 方法
2. 在 `pipeline_config.json` 的 `sources` 段添加配置
3. 无需修改任何现有代码

## 数据说明

| 数据文件 | 格式 | 说明 |
|---------|------|------|
| `pipeline_config.json` | JSON | 管线配置（筛选/分配/信息源/出题） |
| `all_qualifying_games.json` | JSON | 合格游戏列表（filter 产出） |
| `allocation.json` | JSON | 题目分配结果（allocate 产出） |
| `multi_rag.db` | SQLite FTS5 | 全文索引库 |
| `*_multi_rag.json` | JSON | 各游戏题目文件 |

## 依赖

- Python ≥ 3.10
- 仅使用标准库，无需安装第三方包

## License

MIT
