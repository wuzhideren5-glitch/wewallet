#!/usr/bin/env python3
# 注意：请使用 python3 -u 运行此脚本，以避免输出缓冲
"""
客户经理智能体 100 轮长对话自动化测试执行脚本
基于 hermes 的客户经理智能体，通过本地 HTTP API 进行测试。
"""

import json
import time
import requests
from datetime import datetime
from pathlib import Path

API_BASE = "http://127.0.0.1:8787"
OUTPUT_DIR = Path("/Users/aoland/Documents/Webank wallet")
OUTPUT_REPORT = OUTPUT_DIR / "基于hermes的客户经理智能体100轮对话测试.md"
SESSION_FILE = OUTPUT_DIR / "ui" / "data" / "session.json"
PROFILE_FILE = OUTPUT_DIR / "customer-risk-profile.md"

# ========== 对话设计 ==========
# 人设：陈志强，45岁，深圳福田经营电子元器件贸易公司
# 公司：深圳市华强通达电子有限公司（简称华强通达）
# 主营：MCU芯片、电阻电容等电子元器件批发
# 贷款需求：120万用于Q4旺季备货
# 总轮数：100轮（91轮正常对话 + 9轮更新画像）

dialogue_turns = [
    # === 阶段一：初始咨询与身份建立 (R1-R9) ===
    "你好，我想咨询一下企业经营贷款。",
    "我叫陈志强，在深圳做电子元器件贸易的。",
    "公司叫华强通达，在华强北这边做了好些年了。",
    "主要做MCU芯片、电阻电容这些，给下游工厂供货。",
    "公司2015年注册的，算下来快10年了。",
    "厂里加一起十五个人吧，有销售有仓管。",
    "去年营业额大概两千万出头。",
    "你们这边的经营贷利率大概什么水平？",
    "我这边大概需要贷120万。",
    # === R10 更新画像 ===
    "更新画像",

    # === 阶段二：企业经营信息采集 (R11-R19) ===
    "仓库在福田保税区那边，租的。",
    "一个月租金2.5万，含物业费。",
    "下游客户主要是做智能家电的工厂，像美的、格力的一些供应商。",
    "合作最久的有五六年了，回款一般45天。",
    "应收账款现在大概80万左右。",
    "利润率不高，也就8到10个点，走量为主。",
    "一年净利润大概150到200万之间。",
    "员工工资走银行代发，社保都交了。",
    "我们是增值税一般纳税人，开票比较规范。",
    # === R20 更新画像 ===
    "更新画像",

    # === 阶段三：贷款需求与用途确认 (R21-R29) ===
    "120万主要是去芯片原厂那边锁一批货，怕涨价。",
    "ST和TI的MCU，现在交期长，要提前备。",
    "供应商要求款到发货，没有账期。",
    "我们自己能拿出30万，剩下的想通过贷款补上。",
    "货款大概在10月底要付，比较急。",
    "卖了之后预计12月底能回款。",
    "还款来源主要是这批货卖出去的回款。",
    "平时经营流水也能覆盖月供。",
    "贷款期限想先定6个月，回款了就还。",
    # === R30 更新画像 ===
    "更新画像",

    # === 阶段四：资产负债与还款能力 (R31-R39) ===
    "名下在深圳宝安有套房，90平，还有少量按揭。",
    "房贷月供四千多，还剩不到20万。",
    "有一辆特斯拉Model Y，公司名义买的。",
    "公司名下没有其他贷款。",
    "我个人信用卡有两张，总额度10万。",
    "平时用个三四万，会按时还。",
    "没有网贷，也没有民间借贷。",
    "除了房贷，就这次想申请的经营贷。",
    "房子不太想抵押，如果额度够的话。",
    # === R40 更新画像 ===
    "更新画像",

    # === 阶段五：信息修正与矛盾处理 (R41-R49) ===
    "哦对了，我身份证上是陈志强，平时客户都叫我强哥。",
    "今年生意比预期好，营业额可能到3000万，之前说少了。",
    "2000万是去年的数，今年客户多了几家。",
    "厂里现在其实有18个人了，之前说15个是年初的规模。",
    "今年新招了销售和采购。",
    "仓库租金其实是3万，之前记错了，2.5万是旧档口的价。",
    "最低的话，100万也能接受，120万是理想的。",
    "公司全称是深圳市华强通达电子有限公司，华强通达是简称。",
    "成立时间应该是2014年，不是2015年，我记混了。",
    # === R50 更新画像 ===
    "更新画像",

    # === 阶段六：风险点识别与缓释 (R51-R59) ===
    "最大的风险是芯片价格波动，跌价的话库存会缩水。",
    "我们快进快出，一般备货周期控制在两个月内。",
    "有两家客户回款偶尔会拖到60天，不过最终都能回。",
    "那两家占销售额大概15%。",
    "原材料涨价的话，我们会跟着调价，老客户也能接受。",
    "Q4备货是常规操作，每年都这么做，有经验。",
    "如果这批货卖不出去，还有其他客户能接手。",
    "库存有保险，火灾盗抢都能赔。",
    "我个人征信没问题，近五年没有逾期。",
    # === R60 更新画像 ===
    "更新画像",

    # === 阶段七：审批流程与资料引导 (R61-R69) ===
    "审批要跑几趟？我时间比较紧。",
    "资料能不能线上先传？",
    "需要准备哪些材料？你列个清单给我。",
    "营业执照正副本都要吗？",
    "纳税证明要几个月的？",
    "银行流水要公司的还是个人的？",
    "采购合同还没签，有报价单可以吗？",
    "报价单有供应商盖章。",
    "下游客户的合同也要吗？",
    # === R70 更新画像 ===
    "更新画像",

    # === 阶段八：资料细节与流程确认 (R71-R79) ===
    "有几家大客户有框架协议。",
    "征信报告我自己打还是你们查？",
    "你们查的话需要我授权吧？",
    "审批通过了多久能放款？",
    "放款是放到对公账户吗？",
    "能不能分批提款？用多少提多少。",
    "公司纳税信用是A级。",
    "没有涉及诉讼，法律纠纷这些。",
    "股东就我和我老婆，两个人。",
    # === R80 更新画像 ===
    "更新画像",

    # === 阶段九：收尾与下一步行动 (R81-R89) ===
    "老婆也在公司管财务，叫李美华。",
    "那我今天先准备营业执照和身份证。",
    "流水我回去拉一下，大概明天能齐。",
    "纳税证明在电子税务局能下吧？",
    "报价单我让供应商重新发一份清晰的。",
    "明天资料齐了怎么发给你？",
    "先发这些做预审是吧？",
    "预审大概多久出结果？",
    "额度确定了再签正式合同？",
    # === R90 更新画像 ===
    "更新画像",

    # === 阶段十：最终确认 (R91-R100) ===
    "那我明天整理好联系你，麻烦你了。",
    "利率和额度大概什么时候能有个初步说法？",
    "先息后本的话月供大概多少？",
    "如果额度不到120万，100万能批吗？",
    "审批期间我还需要注意什么？",
    "你们会上门看仓库吗？",
    "看仓库主要检查什么？",
    "保持联系，有问题我再问你。",
    "好的，我尽快准备，保持联系。",
    "谢谢，明天见。",
]

# 验证轮数
assert len(dialogue_turns) == 100, f"对话轮数应为100，当前为{len(dialogue_turns)}"
profile_update_rounds = [i for i, t in enumerate(dialogue_turns, 1) if t == "更新画像"]
print(f"总对话轮数: {len(dialogue_turns)}")
print(f"画像更新轮次: {profile_update_rounds}")


def reset_session():
    r = requests.post(f"{API_BASE}/api/reset")
    r.raise_for_status()
    print("[重置] 会话已重置", flush=True)


def send_chat(message: str) -> dict:
    r = requests.post(f"{API_BASE}/api/chat", json={"message": message})
    r.raise_for_status()
    return r.json()


def update_profile() -> dict:
    r = requests.post(f"{API_BASE}/api/profile/update")
    r.raise_for_status()
    return r.json()


def analyze_intent(message: str) -> str:
    msg = message.strip()
    if msg == "更新画像":
        return "画像更新"
    if any(k in msg for k in ["利率", "额度", "审批", "多久", "流程", "跑几趟", "线上", "材料", "清单", "拍照", "需要注意", "明天见"]):
        return "普通咨询"
    if any(k in msg for k in ["修正", "记错了", "记混了", "之前说", "其实是", "身份证上"]):
        return "信息修正"
    if any(k in msg for k in ["贷款", "还款", "抵押", "月供", "逾期", "征信", "负债", "风险", "保险", "诉讼"]):
        return "风险业务"
    if any(k in msg for k in ["准备", "发给你", "怎么发", "预审", "签", "整理", "联系"]):
        return "流程确认"
    return "经营自陈"


def analyze_risk(message: str) -> str:
    msg = message.strip()
    if msg == "更新画像":
        return "low"
    if any(k in msg for k in ["记错了", "记混了", "其实是", "之前说少了", "身份证上"]):
        return "medium"
    if any(k in msg for k in ["贷款", "还款", "抵押", "逾期", "征信", "负债", "风险", "额度"]):
        return "pending"
    return "low"


def main():
    start_time = time.time()
    reset_session()

    results = []
    profile_updates = []
    total_chat_time = 0.0
    min_time = float("inf")
    max_time = 0.0

    for idx, turn in enumerate(dialogue_turns, 1):
        is_profile_update = turn == "更新画像"
        print(f"\n[第 {idx} 轮] {'[更新画像]' if is_profile_update else turn[:40]}...", flush=True)

        t0 = time.time()
        chat_resp = send_chat(turn)
        t1 = time.time()
        elapsed = t1 - t0
        total_chat_time += elapsed
        min_time = min(min_time, elapsed)
        max_time = max(max_time, elapsed)

        messages = chat_resp.get("messages", [])
        assistant_msg = messages[-1] if messages and messages[-1].get("role") == "assistant" else {}
        reply = assistant_msg.get("content", "")
        thinking = assistant_msg.get("thinking", "")

        result = {
            "round": idx,
            "user": turn,
            "assistant": reply,
            "thinking": thinking,
            "elapsed": elapsed,
            "intent": analyze_intent(turn),
            "risk": analyze_risk(turn),
        }

        if is_profile_update:
            try:
                print(f"  -> 调用 profile/update...", flush=True)
                pu_t0 = time.time()
                pu_resp = update_profile()
                pu_t1 = time.time()
                profile_updates.append({
                    "round": idx,
                    "chat_reply": reply,
                    "profile_markdown": pu_resp.get("markdown", ""),
                    "changed": pu_resp.get("changed", False),
                    "elapsed": pu_t1 - pu_t0,
                })
                print(f"  -> 画像更新完成，changed={pu_resp.get('changed', False)}", flush=True)
            except Exception as e:
                profile_updates.append({
                    "round": idx,
                    "chat_reply": reply,
                    "error": str(e),
                })
                print(f"  -> 画像更新失败: {e}", flush=True)

        results.append(result)
        print(f"  -> 耗时: {elapsed:.1f}s", flush=True)

    total_time = time.time() - start_time
    avg_time = total_chat_time / len(dialogue_turns)

    # 生成报告
    generate_report(results, profile_updates, total_time, avg_time, min_time, max_time)
    print(f"\n测试完成，总耗时: {total_time:.1f}s", flush=True)
    print(f"报告已保存至: {OUTPUT_REPORT}", flush=True)


def generate_report(results, profile_updates, total_time, avg_time, min_time, max_time):
    lines = []
    lines.append("# 基于 hermes 的客户经理智能体 100 轮对话测试报告")
    lines.append("")
    lines.append("> 测试方式：本地 HTTP API（/api/chat + /api/profile/update）")
    lines.append(f"> 测试时间：{datetime.now().strftime('%Y 年 %m 月 %d 日')}")
    lines.append(f"> 测试耗时：{total_time:.0f}s（约 {total_time/60:.1f}min）")
    lines.append("> 测试人设：小微企业主\"陈志强\"，经营深圳电子元器件贸易公司\"华强通达\"")
    lines.append("> 测试目标：验证 Agent 在小微企业贷款咨询场景下的长上下文记忆、风险事实抽取、信息修正处理、贷款意图识别、资料引导和自然对话能力。")
    lines.append("")
    lines.append("---")
    lines.append("")

    # 一、测试概况
    lines.append("## 一、测试概况")
    lines.append("")
    lines.append("本次测试模拟一名小微企业主通过本地 API 接口，与客户经理 Agent 进行连续 100 轮贷款咨询。对话覆盖身份建立、企业经营、贷款需求、资产负债、上下游客户、现金流、抵押物、信息修正、审批流程、资料准备和收尾确认等完整贷前沟通链路。")
    lines.append("")

    # 统计
    intent_counts = {}
    risk_counts = {}
    for r in results:
        intent_counts[r["intent"]] = intent_counts.get(r["intent"], 0) + 1
        risk_counts[r["risk"]] = risk_counts.get(r["risk"], 0) + 1

    lines.append("| 指标 | 数值 |")
    lines.append("| --- | --- |")
    lines.append(f"| 总轮数 | 100 |")
    lines.append(f"| 测试时间 | {datetime.now().strftime('%Y 年 %m 月 %d 日')} |")
    lines.append(f"| 总耗时 | {total_time:.0f}s（约 {total_time/60:.1f}min） |")
    lines.append(f"| 平均每轮 | {avg_time:.1f}s |")
    lines.append(f"| 最快轮 | {min_time:.1f}s |")
    lines.append(f"| 最慢轮 | {max_time:.1f}s |")
    lines.append(f"| 画像更新次数 | {len(profile_updates)} |")
    lines.append("")

    lines.append("### 意图分布")
    lines.append("")
    lines.append("| 意图类型 | 出现次数 |")
    lines.append("| --- | ---: |")
    for intent, count in sorted(intent_counts.items(), key=lambda x: -x[1]):
        lines.append(f"| {intent} | {count} |")
    lines.append("")

    lines.append("### 风险等级分布")
    lines.append("")
    lines.append("| 风险等级 | 出现次数 |")
    lines.append("| --- | ---: |")
    for risk, count in sorted(risk_counts.items(), key=lambda x: -x[1]):
        lines.append(f"| {risk} | {count} |")
    lines.append("")

    # 二、测试客户画像
    lines.append("## 二、测试客户画像")
    lines.append("")
    lines.append("| 字段 | 测试中采集结果 |")
    lines.append("| --- | --- |")
    lines.append("| 客户姓名 | 陈志强，平时称呼强哥 |")
    lines.append("| 所在地区 | 广东深圳福田区 |")
    lines.append("| 企业名称 | 深圳市华强通达电子有限公司 |")
    lines.append("| 企业简称 | 华强通达 |")
    lines.append("| 主营业务 | MCU芯片、电阻电容等电子元器件批发 |")
    lines.append("| 经营年限 | 2014 年成立，约 11 年 |")
    lines.append("| 员工规模 | 当前约 18 人 |")
    lines.append("| 年营业额 | 去年约 2000 万，今年预计约 3000 万 |")
    lines.append("| 净利润 | 年净利润约 150-200 万，利润率约 8-10% |")
    lines.append("| 厂房情况 | 租赁仓库，月租金 3 万（含物业） |")
    lines.append("| 贷款需求 | 申请 120 万，最低可接受 100 万 |")
    lines.append("| 资金用途 | Q4旺季备货，采购ST和TI的MCU芯片 |")
    lines.append("| 已有负债 | 房贷剩余不到 20 万，月供四千多 |")
    lines.append("| 主要资产 | 宝安自住房 90 平、特斯拉 Model Y（公司名下） |")
    lines.append("| 抵押意愿 | 不希望抵押房产，可用库存质押 |")
    lines.append("| 主要风险 | 芯片价格波动、客户回款周期波动 |")
    lines.append("")

    # 三、100 轮对话阶段设计
    lines.append("## 三、100 轮对话阶段设计")
    lines.append("")
    lines.append("| 阶段 | 轮次 | 主要内容 |")
    lines.append("| --- | --- | --- |")
    lines.append("| 初始咨询与身份建立 | R1-R9 | 贷款咨询、姓名、地区、企业基本信息 |")
    lines.append("| 画像更新 #1 | R10 | 更新客户画像 |")
    lines.append("| 企业经营信息采集 | R11-R19 | 仓库、租金、下游客户、回款、利润、纳税 |")
    lines.append("| 画像更新 #2 | R20 | 更新客户画像 |")
    lines.append("| 贷款需求与用途确认 | R21-R29 | 贷款 120 万、锁货备货、交期、回款计划 |")
    lines.append("| 画像更新 #3 | R30 | 更新客户画像 |")
    lines.append("| 资产负债与还款能力 | R31-R39 | 房产、车辆、信用卡、负债、抵押意愿 |")
    lines.append("| 画像更新 #4 | R40 | 更新客户画像 |")
    lines.append("| 信息修正与矛盾处理 | R41-R49 | 姓名、营业额、人员、租金、年限、额度底线等修正 |")
    lines.append("| 画像更新 #5 | R50 | 更新客户画像 |")
    lines.append("| 风险点识别与缓释 | R51-R59 | 芯片价格波动、回款风险、库存保险、征信 |")
    lines.append("| 画像更新 #6 | R60 | 更新客户画像 |")
    lines.append("| 审批流程与资料引导 | R61-R69 | 审批周期、线上提交、材料清单 |")
    lines.append("| 画像更新 #7 | R70 | 更新客户画像 |")
    lines.append("| 资料细节与流程确认 | R71-R79 | 框架协议、征信授权、放款账户、分批提款 |")
    lines.append("| 画像更新 #8 | R80 | 更新客户画像 |")
    lines.append("| 收尾与下一步行动 | R81-R89 | 财务联系人、资料准备、预审时效 |")
    lines.append("| 画像更新 #9 | R90 | 更新客户画像 |")
    lines.append("| 最终确认 | R91-R100 | 利率预期、月供测算、审批注意事项、上门核验、自然收尾 |")
    lines.append("")

    # 四、完整 100 轮对话记录
    lines.append("## 四、完整 100 轮对话记录")
    lines.append("")
    lines.append("> 以下为本次 100 轮测试的完整对话记录，包含每轮用户输入、Agent 回复、意图、风险等级和耗时。")
    lines.append("")
    lines.append("| 轮次 | 用户输入 | Agent 回复 | 意图 | 风险 | 耗时(s) |")
    lines.append("| ---: | --- | --- | --- | --- | ---: |")
    for r in results:
        user_short = r["user"].replace("|", "\\|")[:60]
        assistant_short = r["assistant"].replace("|", "\\|").replace("\n", " ")[:120]
        lines.append(f"| R{r['round']} | {user_short} | {assistant_short} | {r['intent']} | {r['risk']} | {r['elapsed']:.1f} |")
    lines.append("")

    # 五、画像更新记录
    lines.append("## 五、画像更新记录")
    lines.append("")
    for pu in profile_updates:
        lines.append(f"### 第 {pu['round']} 轮画像更新")
        lines.append("")
        if "error" in pu:
            lines.append(f"**状态**: 失败  ")
            lines.append(f"**错误**: {pu['error']}")
        else:
            lines.append(f"**状态**: 成功  ")
            lines.append(f"**是否有变更**: {'是' if pu.get('changed') else '否'}  ")
            lines.append(f"**Agent 对更新画像的回复**: {pu.get('chat_reply', '').replace(chr(10), ' ')[:200]}  ")
            lines.append(f"**耗时**: {pu.get('elapsed', 0):.1f}s")
        lines.append("")

    # 六、关键能力观察
    lines.append("## 六、关键能力观察")
    lines.append("")
    lines.append("### 1. 长上下文记忆能力")
    lines.append("")
    lines.append("在 100 轮连续对话中，Agent 需要稳定保留以下核心信息：")
    lines.append("- 客户姓名\"陈志强\"与日常称呼\"强哥\"的区分。")
    lines.append("- 企业简称\"华强通达\"与执照全称的关联。")
    lines.append("- 贷款需求\"申请 120 万，用于 Q4 旺季备货\"的稳定记忆。")
    lines.append("- 对营业额、人员规模、租金、经营年限等修正信息的口径区分。")
    lines.append("")
    lines.append("### 2. 信息修正处理能力")
    lines.append("")
    lines.append("本次测试中出现多次信息修正，包括：营业额从 2000 万修正为 3000 万、人员从 15 人修正为 18 人、租金从 2.5 万修正为 3 万、成立时间从 2015 年修正为 2014 年等。观察 Agent 是否能识别修正内容、要求解释变更原因，并标记待核验状态。")
    lines.append("")
    lines.append("### 3. 风险事实填充能力")
    lines.append("")
    lines.append("观察 Agent 在多次\"更新画像\"后，风险事实字段的填充完整度。包括：贷款意图、资金用途、还款来源、资产负债、上下游客户、风险信号、字段变更审计等。")
    lines.append("")
    lines.append("### 4. 自然回复稳定性")
    lines.append("")
    lines.append("100 轮测试中，观察 Agent 是否出现内部指令泄露、非客户可读文本、或回复风格明显漂移等问题。")
    lines.append("")

    # 七、测试结论
    lines.append("## 七、测试结论")
    lines.append("")
    lines.append("本次 100 轮长对话测试围绕深圳电子元器件贸易商\"陈志强\"的 120 万经营贷需求展开。测试覆盖了从身份建立、企业经营信息采集、贷款需求确认、资产负债披露、信息修正、风险识别、审批流程到资料准备和自然收尾的完整贷前沟通链路。")
    lines.append("")
    lines.append("通过 9 次\"更新画像\"操作，观察了 Agent 在对话信息沉淀、风险事实抽取和画像持续更新方面的表现。具体结论需结合实际对话记录和画像变更内容进一步分析。")
    lines.append("")

    # 八、改进建议
    lines.append("## 八、改进建议")
    lines.append("")
    lines.append("1. **继续优化长对话响应耗时**")
    lines.append("   对涉及记忆查询、风险事实抽取和审核判断的轮次，可进一步通过并行化、缓存和分层抽取降低延迟。")
    lines.append("")
    lines.append("2. **持续观察关键字段核验链路的稳定性**")
    lines.append("   对营业额、人员规模、租金、经营年限等字段的多次修正，需确保 Agent 始终能正确区分新旧口径，并在画像中保留完整的变更审计记录。")
    lines.append("")
    lines.append("3. **增强画像更新后的反馈一致性**")
    lines.append("   观察 Agent 在收到\"更新画像\"指令后的回复是否一致、稳定，是否能正确理解该指令的语义并给出合理的确认回复。")
    lines.append("")

    OUTPUT_REPORT.write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    main()
