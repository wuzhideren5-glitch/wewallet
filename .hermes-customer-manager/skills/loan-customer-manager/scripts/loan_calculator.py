"""
微业贷还款计算器 — 供 Hermes Agent 调用的独立工具。

用法:
  python3 loan_calculator.py 600000 12 0.036
  → 输出 JSON 格式的等额本息还款计划
"""

import sys
import json
import math


def equal_installment(principal: float, months: int, annual_rate: float) -> dict:
    """等额本息计算"""
    monthly_rate = annual_rate / 12
    if monthly_rate == 0:
        monthly_payment = principal / months
        total_interest = 0
    else:
        factor = (1 + monthly_rate) ** months
        monthly_payment = principal * monthly_rate * factor / (factor - 1)
        total_interest = monthly_payment * months - principal

    return {
        "method": "等额本息",
        "principal": round(principal, 2),
        "months": months,
        "annual_rate": f"{annual_rate*100:.2f}%",
        "monthly_rate": f"{monthly_rate*100:.4f}%",
        "monthly_payment": round(monthly_payment, 2),
        "total_payment": round(monthly_payment * months, 2),
        "total_interest": round(total_interest, 2),
    }


def interest_only_daily(principal: float, days: int, annual_rate: float) -> dict:
    """按日计息、随借随还（微业贷模式）"""
    daily_rate = annual_rate / 360
    daily_interest = principal * daily_rate
    
    return {
        "method": "按日计息 随借随还",
        "principal": round(principal, 2),
        "annual_rate": f"{annual_rate*100:.2f}%",
        "daily_interest": round(daily_interest, 2),
        "daily_per_wan": round(daily_rate * 10000, 2),  # 万元日息
        "monthly_interest_30d": round(daily_interest * 30, 2),
        "if_used_90_days_total": round(daily_interest * 90, 2),
        "if_used_180_days_total": round(daily_interest * 180, 2),
    }


def simple_explain(principal: float, annual_rate: float) -> str:
    """生成口语化解释，适合直接发给客户"""
    daily = interest_only_daily(principal, 1, annual_rate)
    wan_rate = daily["daily_per_wan"]
    return (
        f"借{principal/10000:.0f}万的话，按微业贷按日计息，"
        f"一万块一天大概{wan_rate:.1f}块钱利息，"
        f"{principal/10000:.0f}万一天就是{daily['daily_interest']:.0f}块左右。"
        f"用一个月（30天）大概{daily['monthly_interest_30d']:.0f}块利息。"
        f"不用不收钱，随借随还。"
    )


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(json.dumps({"error": "用法: loan_calculator.py <本金> [期限_月] [年利率]", "example": "loan_calculator.py 600000 12 0.036"}, ensure_ascii=False))
        sys.exit(1)
    
    principal = float(sys.argv[1])
    months = int(sys.argv[2]) if len(sys.argv) > 2 else 12
    annual_rate = float(sys.argv[3]) if len(sys.argv) > 3 else 0.036
    
    # 自动修正：如果传入百分比格式（如 3.6），转换为小数（0.036）
    if annual_rate >= 1.0:
        annual_rate = annual_rate / 100.0
    
    result = {
        "daily_mode": interest_only_daily(principal, 1, annual_rate),
        "installment_mode": equal_installment(principal, months, annual_rate),
        "explain_plain_chinese": simple_explain(principal, annual_rate),
    }
    
    print(json.dumps(result, ensure_ascii=False, indent=2))
