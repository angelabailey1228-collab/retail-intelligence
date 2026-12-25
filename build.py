"""Generate an offline Power BI project from the SQL marts and experiment results."""
from __future__ import annotations

import csv
import json
from decimal import Decimal
from fabric_report import BASE, Dataset, Page, emit, AMBER, INT, PCT, USD, PP

ROOT = BASE.parent
S, I, F = "string", "int64", "double"
BAR, COL, LINE = "clusteredBarChart", "clusteredColumnChart", "lineChart"
DESC, ASC = "Descending", "Ascending"


def read(path, name):
    with (path / (name + ".csv")).open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def retail(data):
    study = read(data, "monthly")
    sales = sum(Decimal(r["sales"]) for r in study)
    baskets = sum(int(r["orders"]) for r in study)
    population = read(data, "profile")
    hh = sum(int(r["households"]) for r in population)
    shops = read(data, "store_summary")
    stores = shops[:5]
    ages = [r for r in population if r["age_band"] != "[not observed]"]
    depts = read(data, "departments")[:10]
    store_data = Dataset(
        "门店", "销售额排名前列的门店。来源见 output/store_summary.csv，销售额单位为美元。",
        {"门店编号": S, "金额": F, "篮数": I},
        [[r["store_id"], float(r["sales"]), int(r["orders"])] for r in stores],
        {"门店销售额": ("SUM('门店'[金额])", USD),
         "购物篮数": ("SUM('门店'[篮数])", INT),
         "每篮销售额": ("DIVIDE([门店销售额], [购物篮数])", USD),
         "占全样本销售额": (f"DIVIDE([门店销售额], {sales})", PCT),
         "篮均差额": (f"[每篮销售额] - DIVIDE({sales}, {baskets})", USD)},
        hidden=["金额", "篮数"])
    page = Page(store_data, 1, "门店经营", "高销售门店，靠成交量还是靠客单价？",
                f"交易明细汇总    /    {len(shops)} 家样本店中销售前 {len(stores)} 家", "门店编号",
                ["门店销售额", "购物篮数", "每篮销售额", "占全样本销售额"],
                "高篮数、低篮均的门店可以先试验搭配陈列，观察整篮消费和毛利的变化。购物篮仅覆盖已成交订单。",
                f"全样本销售额 {sales:,.2f} 美元，共 {baskets:,} 篮，篮均 {sales/baskets:.2f} 美元。这里只能观察样本家庭消费，无法测量全部进店客流。")
    page.chart("left", "成交量  /  去重购物篮数", COL, "门店编号", "购物篮数", ("购物篮数", DESC))
    page.chart("right", "消费深度  /  每篮美元金额", COL, "门店编号", "每篮销售额", ("每篮销售额", DESC), AMBER)
    page.table("单店明细  /  篮均差额以全样本为基准", ["门店编号", "门店销售额", "购物篮数", "每篮销售额", "篮均差额", "占全样本销售额"],
               ("门店销售额", DESC))
    yield page

    prof = sum(int(r["households"]) for r in ages)
    if prof != 801:
        raise ValueError("Profile totals do not reconcile")
    age_data = Dataset(
        "画像", "仅保留有年龄信息的家庭，分子和分母均限定在该子样本。",
        {"年龄组": S, "金额": F, "户数": I},
        [[r["age_band"], float(r["sales"]), int(r["households"])] for r in ages],
        {"画像家庭数": ("SUM('画像'[户数])", INT),
         "年龄组销售额": ("SUM('画像'[金额])", USD),
         "户均销售额": ("DIVIDE([年龄组销售额], [画像家庭数])", USD),
         "消费指数": ("100 * DIVIDE([户均销售额], CALCULATE([户均销售额], REMOVEFILTERS('画像')))", "0.0"),
         "画像内户数占比": ("DIVIDE([画像家庭数], CALCULATE([画像家庭数], REMOVEFILTERS('画像')))", PCT),
         "画像内销售占比": ("DIVIDE([年龄组销售额], CALCULATE([年龄组销售额], REMOVEFILTERS('画像')))", PCT)},
        hidden=["金额", "户数"])
    page = Page(age_data, 2, "家庭画像", "哪些年龄组家庭多，哪些组户均消费高？",
                f"交易明细汇总    /    画像覆盖 {prof:,} 户，约占全样本 {prof/hh:.1%}", "年龄组",
                ["画像家庭数", "年龄组销售额", "户均销售额", "消费指数"],
                "把画像内的户均消费设为 100。可优先访谈高指数组，核实品类偏好，再以行为分群开展小规模试验。",
                f"年龄信息仅覆盖 {prof:,} / {hh:,} 户。选择偏差可能改变组间排序，不能将结果外推至其他家庭。")
    page.chart("left", "规模  /  有年龄信息的家庭数", COL, "年龄组", "画像家庭数")
    page.chart("right", "价值  /  每户美元金额", COL, "年龄组", "户均销售额", tint=AMBER)
    page.table("结构比较  /  分母固定为全部画像家庭", ["年龄组", "画像家庭数", "画像内户数占比", "年龄组销售额", "画像内销售占比", "户均销售额", "消费指数"], ("年龄组", ASC))
    yield page

    dept_data = Dataset(
        "部门", "销售额前十部门，分母含未展示部门与无法匹配商品的交易。",
        {"商品部门": S, "金额": F}, [[r["department"], float(r["sales"])] for r in depts],
        {"部门数": ("COUNTROWS('部门')", INT),
         "部门销售额": ("SUM('部门'[金额])", USD),
         "部门销售份额": (f"DIVIDE([部门销售额], {sales})", PCT),
         "所选首位占比": ("DIVIDE(MAX('部门'[金额]), [部门销售额])", PCT),
         "全榜排名": ("IF(HASONEVALUE('部门'[商品部门]), RANKX(ALL('部门'[商品部门]), [部门销售额], , DESC, DENSE))", INT),
         "累计份额": (f"VAR Cut = [部门销售额] RETURN IF(HASONEVALUE('部门'[商品部门]), DIVIDE(SUMX(FILTER(ALL('部门'), '部门'[金额] >= Cut), '部门'[金额]), {sales}))", PCT)},
        hidden=["金额"])
    page = Page(dept_data, 3, "品类结构", "哪些部门值得优先排查缺货和货架损失？",
                f"交易明细汇总    /    销售额前 {len(depts)} 个部门", "商品部门",
                ["部门数", "部门销售额", "部门销售份额", "所选首位占比"],
                "先在高份额部门核对补货频率，再按毛利和缺货损失排序。燃油与日用品的购买场景应分别评估。",
                "累计份额按完整榜单从高到低计算，分母为全样本销售额。榜单外还有其他部门及无法匹配商品的交易。")
    page.chart("tall", "销售额  /  美元", BAR, "商品部门", "部门销售额", ("部门销售额", DESC))
    page.table("优先级  /  选择部门后仍保留原榜排名", ["全榜排名", "商品部门", "部门销售额", "部门销售份额", "累计份额"], ("部门销售额", DESC), tall=True)
    yield page

    rules = read(data, "rules")
    records = [[f"R{i:02d}", r["a"], r["b"], float(r["lift"]), int(r["q4_ab"]),
                float(r["q4_confidence"]) if r["q4_confidence"] else None,
                float(r["q4_lift"]) if r["q4_lift"] else None] for i, r in enumerate(rules, start=1)]
    pair_data = Dataset(
        "关联规则", "按前九个月提升度入选，按第四季度复核。成对规则共享购物篮，不可把各组合的共购次数相加当作独立篮数。",
        {"组合编号": S, "品类A": S, "品类B": S, "初期": F, "后期篮": I, "后期置信度": F, "后期": F},
        records,
        {"入选组合数": ("COUNTROWS('关联规则')", INT),
         "四季度仍高于一": ("COALESCE(COUNTROWS(FILTER('关联规则', '关联规则'[后期] > 1)), 0)", INT),
         "历史提升度中位数": ("MEDIAN('关联规则'[初期])", "0.00"),
         "四季度提升度中位数": ("MEDIAN('关联规则'[后期])", "0.00"),
         "四季度共购篮数": ("SELECTEDVALUE('关联规则'[后期篮])", INT),
         "四季度置信度": ("SELECTEDVALUE('关联规则'[后期置信度])", PCT)},
        hidden=["初期", "后期篮", "后期置信度", "后期"])
    page = Page(pair_data, "e4ed247c079fc1f5fc8f", "搭配机会", "哪些同篮组合到四季度仍有正关联？",
                "1–9 月入选    /    10–12 月复核", "组合编号",
                ["入选组合数", "四季度仍高于一", "历史提升度中位数", "四季度提升度中位数"],
                "先看组合的四季度提升度是否仍大于 1，再看共购篮数能否支撑陈列试点。提升度衡量关联强度，无法证明增量。",
                "编号按历史提升度降序排列，横轴代表不同组合。置信度为买 A 的篮中也买 B 的比例。提升度等于该比例除以 B 的总体购买率。")
    page.chart("wide", "逐组提升度  /  横轴按前九个月排名，每个编号只对应一个组合", COL, "组合编号", ["历史提升度中位数", "四季度提升度中位数"])
    page.table("组合明细  /  选择编号可单独查看", ["组合编号", "品类A", "品类B", "历史提升度中位数", "四季度提升度中位数", "四季度共购篮数", "四季度置信度"], ("组合编号", ASC))
    yield page

    placements = {"Neither": "未见陈列或邮报", "Display": "仅陈列", "Mailer": "仅邮报",
                  "Both": "陈列与邮报", "Unmatched": "未匹配记录"}
    records = [[placements[r["placement"]], int(r["lines"]), float(r["sales"]), float(r["deal_share"])]
               for r in read(data, "placement")]
    match_data = Dataset(
        "促销形式", "门店、商品、周层面的促销记录与成交明细左连接。仅衡量成交结构，未观测到所有曝光、零销量和铺货机会。",
        {"促销记录": S, "交易行": I, "金额": F, "折扣占比": F}, records,
        {"所选销售额": ("SUM('促销形式'[金额])", USD),
         "所选交易行": ("SUM('促销形式'[交易行])", INT),
         "折扣行比例": ("DIVIDE(SUMX('促销形式', '促销形式'[折扣占比] * '促销形式'[交易行]), [所选交易行])", PCT),
         "占总销售额": ("DIVIDE([所选销售额], CALCULATE([所选销售额], REMOVEFILTERS('促销形式')))", PCT)},
        hidden=["交易行", "金额", "折扣占比"])
    page = Page(match_data, "3aa372ea60932f41b3ab", "促销渠道", "陈列和邮报同时出现时，折扣行比例有多高？",
                "交易明细汇总    /    商品 × 门店 × 周", "促销记录",
                ["所选销售额", "所选交易行", "折扣行比例", "占总销售额"],
                "同一购物篮可含不同促销形式。明细行可以加总，不能把各组订单量直接相加。未匹配记录不能视为没有促销。",
                "折扣行比例按成交行数加权。渠道选择与选品可能相互影响，不能从这里估计陈列、邮报或两者组合带来的增量。")
    page.chart("tall", "折扣行比例  /  分母为该组成交行数", BAR, "促销记录", "折扣行比例", ("折扣行比例", DESC))
    page.table("成交构成  /  基准为全样本销售额", ["促销记录", "所选销售额", "所选交易行", "折扣行比例", "占总销售额"], ("所选销售额", DESC), tall=True)
    yield page


def experiment(data):
    arms = read(data, "hillstrom_arms")
    ate = read(data, "hillstrom_ate")
    costs = read(data, "hillstrom_economics")
    run = json.loads((data / "hillstrom_run.json").read_text(encoding="utf-8-sig"))
    source = "公开汇总复算" if run["mode"] == "published_aggregates_only" else "独立实验"
    labels = {"Mens": "男装邮件", "Womens": "女装邮件", "Control": "不发邮件"}
    contrasts = {r["arm"]: r for r in ate if r["metric"] == "conversion" and r["reference"] == "Control"}
    rows = []
    for r in arms:
        v = r["arm"]
        ci = [float(contrasts[v][key]) * 100 for key in ["ci_low", "ci_high"]] if v in contrasts else [None, None]
        rows.append([labels[v], int(r["n"]), int(r["visits"]), int(r["conversions"]), *ci])
    if len(rows) != 3 or sum(r[1] for r in rows) != 64_000 or len(contrasts) != 2:
        raise ValueError("Missing experimental arms")
    trials = Dataset(
        "邮件", "Hillstrom 两周随机营销实验。两组置信区间分别与不发邮件比较，单位为百分点。",
        {"分组": S, "人数": I, "访问": I, "购买": I, "下界": F, "上界": F}, rows,
        {"随机分配人数": ("SUM('邮件'[人数])", INT),
         "购买人数": ("SUM('邮件'[购买])", INT),
         "访问率": ("DIVIDE(SUM('邮件'[访问]), [随机分配人数])", PCT),
         "转化率": ("DIVIDE([购买人数], [随机分配人数])", PCT),
         "转化提升": ("IF(HASONEVALUE('邮件'[分组]) && SELECTEDVALUE('邮件'[分组]) <> \"不发邮件\", 100 * ([转化率] - CALCULATE([转化率], REMOVEFILTERS('邮件'), '邮件'[分组] = \"不发邮件\")))", PP),
         "区间下限": ("SELECTEDVALUE('邮件'[下界])", PP),
         "区间上限": ("SELECTEDVALUE('邮件'[上界])", PP)}, hidden=["人数", "访问", "购买", "下界", "上界"])
    page = Page(trials, 6, "邮件实验", "发哪种邮件更能带动购买？",
                f"Hillstrom    /    {source}    /    随机分组", "分组",
                ["随机分配人数", "购买人数", "访问率", "转化率"],
                "访客可能受邮件影响，因此按随机分配人数计算转化率。pp 表示百分点，表中为相对不发邮件组的差值及逐项 95% 置信区间。",
                "男装和女装指邮件内容。筛选一组后，对照基准仍保留。上方汇总率描述所选人群，不表示处理效应。")
    page.chart("left", "访问率  /  两周内访问网站", COL, "分组", "访问率", ("访问率", DESC))
    page.chart("right", "转化率  /  两周内发生购买", COL, "分组", "转化率", ("转化率", DESC), AMBER)
    page.table("增量转化  /  对照组无自身比较", ["分组", "随机分配人数", "购买人数", "访问率", "转化率", "转化提升", "区间下限", "区间上限"], ("转化率", DESC))
    yield page

    scenarios = {(float(r["margin"]), float(r["cost"]), r["arm"]): r for r in costs}
    if len(scenarios) != len(costs):
        raise ValueError("Duplicate economic scenarios")
    cases = sorted(set((m, c) for m, c, _ in scenarios))
    rows = []
    for m, c in cases:
        m1, m2 = [scenarios[m, c, arm] for arm in ("Mens", "Womens")]
        rows.append([f"{m:.0%}", f"{m:.0%}  /  {c:.2f}", f"{c:.2f} 美元", c, float(m1["break_even_cost"]),
                     float(m2["break_even_cost"]), float(m1["net_per_1k"]), float(m2["net_per_1k"])])
    budget = Dataset(
        "情景", "毛利率和发送成本均为假设。金额取 Hillstrom 实验的均值差，未使用 Complete Journey 数据。",
        {"假设毛利率": S, "毛利率与单价": S, "单封成本": S, "单价": F, "男装临界": F, "女装临界": F, "男装净额": F, "女装净额": F}, rows,
        {"成本情景数": ("COUNTROWS('情景')", INT),
         "男装为正的情景数": ("COALESCE(COUNTROWS(FILTER('情景', '情景'[男装净额] > 0)), 0)", INT),
         "女装为正的情景数": ("COALESCE(COUNTROWS(FILTER('情景', '情景'[女装净额] > 0)), 0)", INT),
         "两者均无正贡献": ("COALESCE(COUNTROWS(FILTER('情景', '情景'[女装净额] <= 0 && '情景'[男装净额] <= 0)), 0)", INT),
         "男装千封净额": ("SELECTEDVALUE('情景'[男装净额])", USD),
         "女装千封净额": ("SELECTEDVALUE('情景'[女装净额])", USD),
         "男装单封上限": ("SELECTEDVALUE('情景'[男装临界])", '"$"0.0000'),
         "优先测试": ('IF(HASONEVALUE(\'情景\'[毛利率与单价]), SWITCH(TRUE(), MAX([男装千封净额], [女装千封净额]) <= 0, "不发送", [男装千封净额] > [女装千封净额], "男装", [女装千封净额] > [男装千封净额], "女装", "并列"))', None),
         "女装单封上限": ("SELECTEDVALUE('情景'[女装临界])", '"$"0.0000')},
         hidden=["男装净额", "女装净额", "男装临界", "女装临界", "单价"])
    page = Page(budget, 7, "投放边界", "单封成本涨到多少时，应暂停投放？",
                f"Hillstrom    /    {source}    /    情景假设", ["假设毛利率", "单封成本"],
                ["成本情景数", "男装为正的情景数", "女装为正的情景数", "两者均无正贡献"],
                "千封净额 = 1,000 ×（人均消费增量 × 假设毛利率 − 单封发送成本）。若两种方案都不赚钱，可保留预算。",
                "货币单位为美元，单封上限为保本成本。结果是基于样本均值的情景估算，未计入固定成本和长期影响。情景计数不代表盈利概率。")
    page.chart("tall", "千封净额  /  纵轴为毛利率与单封成本", BAR, "毛利率与单价", ["男装千封净额", "女装千封净额"])
    page.table("临界成本与净贡献  /  按点估计选择待验证方案", ["毛利率与单价", "男装单封上限", "女装单封上限", "男装千封净额", "女装千封净额", "优先测试"], ("毛利率与单价", ASC), tall=True)
    yield page



def monthly(data):
    records = read(data, "monthly")
    rows = []
    for r in records:
        month = r["month"][:7]
        households, orders, sales = int(r["households"]), int(r["orders"]), float(r["sales"])
        repeat = float(r["repeat_rate"])
        retention = float(r["retention"]) if r["retention"] else None
        if not (households <= orders and 0 <= repeat <= 1 and
                (retention is None or 0 <= retention <= 1)):
            raise ValueError(f"Bad monthly denominator or rate: {month}")
        for actual, expected in ((sales / orders, float(r["aov"])), (orders / households, float(r["frequency"]))):
            if abs(actual - expected) > 0.0051:
                raise ValueError(f"Monthly ratio mismatch: {month}")
        rows.append([month, households, orders, sales, repeat, retention])
    rows.sort()
    if len(rows) < 2 or len(set(r[0] for r in rows)) != len(rows):
        raise ValueError("Expected one row per month")
    if rows[0][-1] is not None or any(row[-1] is None for row in rows[1:]):
        raise ValueError("Only first month should have blank retention")
    model = Dataset(
        "月度经营", "按营业月汇总的真实交易，指标由 output/monthly.csv 提供。留存率以完整上月为分母。",
        {"营业月": S, "家庭数": I, "篮数": I, "入账": F, "复购": F, "留存": F},
        rows, {"销售额": ("SUM('月度经营'[入账])", USD),
               "订单数": ("SUM('月度经营'[篮数])", INT),
               "客单价": ("DIVIDE([销售额], [订单数])", USD),
               "活跃家庭": ("SELECTEDVALUE('月度经营'[家庭数])", INT),
               "月户均频次": ("DIVIDE([订单数], SUM('月度经营'[家庭数]))", "0.00"),
               "月内复购率": ("DIVIDE(SUMX('月度经营', '月度经营'[复购] * '月度经营'[家庭数]), SUM('月度经营'[家庭数]))", PCT),
               "月留存均值": ("AVERAGE('月度经营'[留存])", PCT)},
        hidden=["家庭数", "篮数", "入账", "复购", "留存"])
    page = Page(model, 0, "经营总览", "销售额的变化来自订单量还是客单价？",
                f"交易明细汇总    /    {rows[0][0]} 至 {rows[-1][0]}    /    美元", "营业月",
                ["销售额", "订单数", "客单价", "月留存均值"],
                "月内复购率衡量当月下单至少两次的家庭占比。月留存衡量上月活跃家庭中，本月仍有购买的比例。",
                "上方留存均值等权计算，首月无上月样本，按空值排除。切换月份不改变其上月基准。客单价按订单量加权。")
    page.chart("left", "经营趋势  /  月度销售额（美元）", COL, "营业月", "销售额")
    page.chart("right", "购买延续性  /  当月复购与跨月留存", LINE, "营业月", ["月内复购率", "月留存均值"])
    page.table("月度经营明细  /  活跃家庭在各月内独立去重", ["营业月", "销售额", "订单数", "客单价", "活跃家庭", "月户均频次", "月内复购率", "月留存均值"], ("营业月", ASC))
    return page

def mix(data):
    raw = read(data, "bi_mix")
    rows = [[r["month"][:7], r["store_id"], r["department"] or "未映射",
             float(r["sales"]), int(r["lines"])] for r in raw]
    rows.sort()
    if len(set(tuple(r[:3]) for r in rows)) != len(rows):
        raise ValueError("Duplicate month × store × department cells")
    ds = Dataset(
        "经营切片", "交易表按月份、门店和商品部门聚合。保留缺少部门映射的交易。不可跨部门相加的订单量在此页不展示。",
        {"月份": S, "门店代码": S, "部门名称": S, "金额": F, "行数": I}, rows,
        {"切片销售额": ("SUM('经营切片'[金额])", USD),
         "交易明细行数": ("SUM('经营切片'[行数])", INT),
         "有交易的门店": ("DISTINCTCOUNT('经营切片'[门店代码])", INT),
         "有交易的月数": ("DISTINCTCOUNT('经营切片'[月份])", INT),
         "占全部部门": ("DIVIDE([切片销售额], CALCULATE([切片销售额], REMOVEFILTERS('经营切片'[部门名称])))", PCT),
         "占所选门店": ("DIVIDE([切片销售额], CALCULATE([切片销售额], ALLSELECTED('经营切片'[门店代码])))", PCT)},
        hidden=["金额", "行数"])
    page = Page(ds, 8, "交叉诊断", "哪些门店最值得做品类试点？", "全量交易聚合",
                ["月份", "门店代码", "部门名称"],
                ["切片销售额", "交易明细行数", "有交易的门店", "占全部部门"],
                "先选商品部门，再比较各店对该部门的依赖程度与贡献。可优先在同类门店间配对试验，控制基期销量差异。",
                "占全部部门保留月份和门店条件。占所选门店保留部门和月份条件。交易明细行数不能替代去重订单数。")
    page.chart("left", "所选范围  /  月度销售额（美元）", COL, "月份", "切片销售额")
    page.chart("right", "部门构成  /  销售额降序（美元）", BAR, "部门名称", "切片销售额", ("切片销售额", DESC), AMBER)
    page.table("门店比较  /  支持按列排序", ["门店代码", "有交易的月数", "切片销售额", "交易明细行数", "占全部部门", "占所选门店"], ("切片销售额", DESC))
    return page



def segments(data):
    records = read(data, "segments")
    rows = [[r["segment"], int(r["households"]), float(r["monetary"]), float(r["frequency"]),
             float(r["recency"]), float(r["return_rate"]), float(r["future_revenue"]),
             float(r["future_mean_lo"]), float(r["future_mean_hi"])] for r in records]
    rows.sort()
    if not all(0 <= r[5] <= 1 and r[1] > 0 and r[7] <= r[8] for r in rows):
        raise ValueError("Unexpected segment profile")
    def avg(column):
        return f"DIVIDE(SUMX('客群', '客群'[户数] * '客群'[{column}]), [分群家庭数])"

    ds = Dataset(
        "客群", "1–9 月活跃家庭分群，按历史户均消费降序命名。用 10–12 月表现验证历史分群。",
        {"分群编号": S, "户数": I, "历史消费": F, "历史频次": F, "最近间隔": F, "回购率": F,
         "后期销售": F, "区间低": F, "区间高": F}, rows,
        {"分群家庭数": ("SUM('客群'[户数])", INT),
         "历史户均消费": (avg("历史消费"), USD),
         "历史户均频次": (avg("历史频次"), "0.0"),
         "距末次消费天数": (avg("最近间隔"), "0.0"),
         "四季度回购率": (avg("回购率"), PCT),
         "四季度销售额": ("SUM('客群'[后期销售])", USD),
         "四季度户均消费": ("DIVIDE([四季度销售额], [分群家庭数])", USD),
         "四季度销售份额": ("DIVIDE([四季度销售额], CALCULATE([四季度销售额], REMOVEFILTERS('客群')))", PCT),
         "均值下限": ("SELECTEDVALUE('客群'[区间低])", USD),
         "均值上限": ("SELECTEDVALUE('客群'[区间高])", USD)},
        hidden=["户数", "历史消费", "历史频次", "最近间隔", "回购率", "后期销售", "区间低", "区间高"])
    page = Page(ds, 9, "行为客群", "历史高消费家庭，四季度还会回来吗？",
                "1–9 月分群    /    10–12 月留出验证", "分群编号",
                ["分群家庭数", "四季度回购率", "四季度户均消费", "四季度销售份额"],
                "按历史户均消费从高到低编号。四季度回购率衡量各组家庭在留出期内至少再购物一次的比例。",
                "销售份额只覆盖历史活跃家庭。区间按给定分群重抽样，描述四季度户均消费的不确定性。高消费不能证明营销响应更强。")
    page.chart("left", "客群延续性  /  四季度回购率", COL, "分群编号", "四季度回购率")
    page.chart("right", "后续价值  /  四季度户均消费（美元）", COL, "分群编号", "四季度户均消费", tint=AMBER)
    page.table("历史特征与后续价值  /  上下限为四季度户均消费的 95% 区间", ["分群编号", "分群家庭数", "距末次消费天数", "历史户均频次", "历史户均消费", "四季度户均消费", "均值下限", "均值上限"], ("分群编号", ASC))
    return page


def generate():
    output = ROOT / "output"
    return [monthly(output), mix(output), segments(output), *retail(output), *experiment(output)]


if __name__ == "__main__":
    pages = generate()
    emit(pages)
    print(f"Generated {len(pages)} pages, {sum(len(p.items) for p in pages)} visuals, "
          f"{sum(len(p.dataset.measures) for p in pages)} DAX measures.")
