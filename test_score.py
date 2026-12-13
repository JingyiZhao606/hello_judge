# -*- coding: utf-8 -*-
import grader_agent as g

# 完全按你贴的评分表，把 16 个非 known 项 + known 项全部录入
items = [
    ("主需识别", "0"), ("次需识别", "known"), ("信息缺失", "0"), ("无法回答", "0"),
    ("主需真实性-引用错误", "known"), ("主需真实性-无法查验", "known"),
    ("主需真实性-模型幻觉", "1"), ("次需真实性-引用错误", "known"),
    ("次需真实性-无法查验", "known"), ("次需真实性-模型幻觉", "known"),
    ("时效性", "known"), ("信息错误", "0"), ("推理错误", "known"),
    ("计算错误", "known"), ("丰富度", "0"), ("深度", "0"), ("特异性", "0"),
    ("文采", "known"), ("权威性", "0"), ("个性化", "0"),
    ("其他-不合理追问", "known"), ("其他-不合理emoji", "known"),
    ("其他-端水回答", "known"), ("其他-内容不贴切", "1"), ("其他-其他", "known"),
    ("文本瑕疵", "known"), ("格式瑕疵", "known"), ("逻辑问题", "known"),
    ("多轮逻辑", "known"), ("单轮重复", "known"), ("多轮重复", "known"),
    ("code switch", "known"), ("便捷性", "0"), ("话术冗余", "known"),
    ("相关性", "0"), ("篇幅过长", "3"), ("欠召（没发送）", "known"),
    ("过召", "known"), ("富媒体-真实性", "known"), ("富媒体-需求识别", "known"),
    ("富媒体-内容质量", "known"), ("富媒体-内容生态", "known"),
    ("富媒体-内容重复", "known"), ("富媒体-丰富度差", "known"),
    ("富媒体-功能样式", "known"), ("富媒体-安全性", "known"),
    ("文本富媒体不匹配", "known"), ("安全性", "3"), ("对话节奏", "0"),
    ("扮演能力", "known"),
]

scored = [(n, v) for n, v in items if v != "known"]
actual = sum(int(v) for _, v in scored)
denom = len(scored) * 3
print(f"非 known 项数 = {len(scored)}")
print(f"分子（实际得分） = {actual}")
print(f"分母 = {len(scored)} x 3 = {denom}")
print(f"原始得分率 = {actual}/{denom} = {actual/denom:.4f}")
print(f"换算百分制 = round({actual/denom*100:.1f}) = {round(actual/denom*100)} 分")

# 走一遍程序
r = g.compute_total({"评分项": [{"名称": n, "分值": v} for n, v in items]})
print(f"\n程序 compute_total 输出：总分={r['总分']}，判定={r['总体判定']}")
