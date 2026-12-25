# Retail Intelligence

**FMCG retail analytics · Shopper insights · Incremental marketing**  
PostgreSQL 16 / Power BI Desktop / Python

[在线交互分析](https://angelabailey1228-collab.github.io/retail-intelligence/) · [11 页管理层报告](Retail_Intelligence.pdf) · [Power BI 看板](Retail_Intelligence.pbix) · [完整源码与可编辑 PBIP](Retail_Intelligence_Source.zip)

零售商的 12 月销售额涨了 9.25%，但活跃家庭只多了 1 户。经营团队应该把预算投向获客、购物篮组合，还是精准邮件？我先用家庭交易面板定位增长来源，随后在独立随机实验中评估不同名单策略。两个样本没有关联，也没有跨样本迁移效应。

| 业务问题 | 数据证据 | 决策建议 |
|---|---|---|
| 12 月增长来自哪里 | 较 11 月增收 $35,693.24，客单价贡献约 68.2% | 回到购物篮核查购买量、价格和品类结构 |
| 489 个重点服务名额给谁 | 按历史消费选取覆盖候选家庭第四季度销售的 50.57%，等权 RFM 覆盖 46.97% | 历史消费排序决定优先级，分群用于沟通内容。覆盖不代表增量 |
| 哪些组合值得试点 | 第四季度 980 个猫粮篮中有 206 个含猫砂，提升度 17.82 | 先试邻近陈列，保持原价并随机选店 |
| 该追加面包推广吗 | 534 个孤立标记周中，目标单品当周均增 $0.070，同类其他均减 $0.985 | 核查同期促销、缺货与替代，比较三周品类合计。观察差异不作因果解释 |
| 增量模型是否更赚钱 | 因果森林相对购买预测每千名候选人估计多 $2.42，配对 95% 区间 [−93.40, 98.24] | 保留等预算对照再做试验，不根据点估计直接扩量 |

## 从 SQL 追到决策

根目录提供主要代码的在线阅读副本。**运行请先下载并解压 [Retail_Intelligence_Source.zip](Retail_Intelligence_Source.zip)**，它保留了完整的 200 个文件及目录结构、数据字典、模型、测试和结果快照。下载 PBIX 后可直接用 Power BI Desktop 打开 10 页交互报表。也可单独保存 `index.html` 离线浏览。

| 环节 | 可直接阅读的实现 |
|---|---|
| 1,469,307 行交易和 20,940,529 行推广 | [入库](00_load.sql) · [清洗、索引与篮级数据](10_core.sql) · [25 项断言](50_quality.sql) |
| 2,469 户家庭、155,848 个篮、457 家店 | [增长拆分、留存和生命周期](20_growth.sql) · [客群留出验证](segments.py) |
| 品类组合、品牌转换、渠道协同、促销蚕食 | [购物篮](30_merchandise.sql) · [门店商品周](40_promotion.sql) · [14 个取数案例](90_lab.sql) |
| 64,000 人邮件实验 | [分层效果、诚实分割森林、AIPW 与有限预算分配](hillstrom.py) |
| Power BI | [数据模型和 DAX 生成](build.py) · [打包报表](Retail_Intelligence.pbix) |

在解压后的源码根目录阅读 `docs/reproduce.md`。安装依赖后，`python run.py --check` 验证离线结果，`python run.py --full` 可从原始数据重建，`python run.py --sql` 打开项目专属的交互 SQL 会话。已在两个独立本地集群复算，38 份 CSV、网页和 Power BI 语义模型一致。计时与执行计划受机器负载和缓存影响。

## 数据边界

[The Complete Journey](https://bradleyboehmke.github.io/completejourney/) 使用 [Python 发行版](https://pypi.org/project/completejourney-py/0.1.0/) 的 2017 年样本。全年样本销售额 $4,596,039.58，含燃油。门店与渠道比较只代表面板内可观察交易。周度比较使用第 2 至 52 周。

[Hillstrom 实验](https://blog.minethatdata.com/2008/03/minethatdata-e-mail-analytics-and-data.html) 独立评估邮件对两周购买的影响。主情景假设贡献毛利率 35%、每封成本 $0.10、名额 20%。投放金额属于留出集模拟，未在企业实际实施。

独立分析作品。仅公开代码和聚合结果。原始数据按提供方条件使用。
