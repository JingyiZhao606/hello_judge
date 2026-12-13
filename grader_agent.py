# -*- coding: utf-8 -*-
"""
机评 Agent（基于 rub 标签体系）
====================================================
特点：
  1. 大脑 = DeepSeek LLM（OpenAI 兼容接口，直接用 openai SDK 调）
  2. 能调用工具 / MCP（示例：query_train_tickets 对应 12306 MCP）
  3. ReAct 循环：模型要工具 → 执行 → 结果回喂 → 直到输出最终 JSON 评分

依赖：pip install openai python-dotenv
环境变量（.env 文件）：
  DEEPSEEK_API_KEY=sk-xxxx
  DEEPSEEK_BASE_URL=https://api.deepseek.com   （可选，默认即这个）
没配 key 时自动降级为 mock 模式，离线也能演示输出格式。
====================================================
"""

import json
import os
import re

try:
    from dotenv import load_dotenv
    load_dotenv()  # 从 .env 读 DEEPSEEK_API_KEY
except ImportError:
    pass  # 没装 python-dotenv 也能跑（mock 模式）

SYSTEM_PROMPT_PATH = os.path.join(os.path.dirname(__file__), "grader_prompt.md")
TAG_DEF_PATH = os.path.join(os.path.dirname(__file__), "tag_definitions.json")


# ============================================================
# 第 1 部分：工具定义（Tool）—— 这里演示「接 MCP」的方式
# ============================================================

def get_tag_definitions(tag_names: list) -> str:
    """批量查询多个评分标签的详细定义。一次传一列表，避免逐个查询吃掉 agent loop 步数。"""
    with open(TAG_DEF_PATH, encoding="utf-8") as f:
        data = json.load(f)

    # 建一个全局索引：标签名 → (大类, 定义)
    index = {}
    for category, tags in data.items():
        if category.startswith("_"):
            continue
        for name, info in tags.items():
            index[name] = {"大类": category, "定义": info["def"], "示例": info.get("示例", "")}

    result = {}
    missing = []
    for name in tag_names:
        if name in index:
            result[name] = index[name]
        else:
            missing.append(name)

    output = {"已查到": result}
    if missing:
        output["未找到"] = missing
    return json.dumps(output, ensure_ascii=False)


def query_train_tickets(departure: str, arrival: str, date: str) -> str:
    """查询 12306 余票（生产环境里这个函数内部调用 12306 MCP 的
    get-tickets 工具，比如机评一道"火车票"类题目时用来核对事实）。"""
    # === 生产接法（示意）===
    # from mcp import ClientSession
    # async with ClientSession(...) as session:
    #     result = await session.call_tool("get-tickets",
    #         {"departure_station": departure, "arrival_station": arrival, "date": date})
    #     return str(result)
    # === 离线 mock（采用真实 12306 数据：2026-12-20 北京南→上海虹桥）===
    # 真实车次为 G531/G547/G1/G3/G5…，**根本没有 G101**
    return json.dumps({
        "date": date, "from": departure, "to": arrival,
        "real_trains": ["G531(06:08)", "G547(06:18)", "G1(06:30)", "G3(06:52)",
                        "G5(07:00)", "G7(07:30)", "G9(08:00)"],
        "note": "共 40+ 班高铁。真实车次列表中【不存在 G101】。"
                "G7/G9 等热门车次商务座无票，二等座多为有票。",
    }, ensure_ascii=False)


def search_web(query: str) -> str:
    """联网搜索，用于核对答案中的时效性/事实性声明。"""
    return f"（mock 搜索）关于「{query}」的前 3 条结果摘要：……（生产环境接真实搜索 API / MCP）"


def get_current_datetime() -> str:
    """获取当前真实日期和时间。用于核对答案中是否有时间相关的错误
    （如"今天"说的是几号、答案是否声称了过时/未来的日期）。"""
    from datetime import datetime
    now = datetime.now()
    weekdays = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]
    return json.dumps({
        "当前日期": now.strftime("%Y-%m-%d"),
        "当前时间": now.strftime("%H:%M:%S"),
        "星期": weekdays[now.weekday()],
        "提示": "用于核对答案中关于'今天/现在/实时'等时间表述是否准确",
    }, ensure_ascii=False)


# 工具注册表：名字 → 函数
TOOL_REGISTRY = {
    "get_tag_definitions": get_tag_definitions,
    "query_train_tickets": query_train_tickets,
    "search_web": search_web,
    "get_current_datetime": get_current_datetime,
}

# 给 DeepSeek 看的工具 schema（OpenAI function calling 格式）
TOOLS_SCHEMA = [
    {
        "type": "function",
        "function": {
            "name": "get_tag_definitions",
            "description": "批量查询多个评分标签的详细定义。请把所有拿不准的标签名一次性放在列表里传入，不要逐个查询。",
            "parameters": {
                "type": "object",
                "properties": {
                    "tag_names": {
                        "type": "array", "items": {"type": "string"},
                        "description": "拿不准的标签名列表，如 ['主需真实性-模型幻觉', '时效性', '文本瑕疵']",
                    },
                },
                "required": ["tag_names"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "query_train_tickets",
            "description": "查询12306火车余票。当待评答案中涉及火车票/车次/余票等需要核对的事实时调用。",
            "parameters": {
                "type": "object",
                "properties": {
                    "departure": {"type": "string", "description": "出发站中文名"},
                    "arrival": {"type": "string", "description": "到达站中文名"},
                    "date": {"type": "string", "description": "出发日期，如 2026-12-20"},
                },
                "required": ["departure", "arrival", "date"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_web",
            "description": "联网搜索。当待评答案的事实性声明无法凭模型知识判断、且可能涉及时效性时调用。",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string", "description": "搜索关键词"}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_current_datetime",
            "description": "获取当前真实日期和时间（含星期）。当待评答案中出现「今天/现在/实时/今日」等时间表述，或答案声称的日期可能过时/错误时调用，用于核对时效性。无需参数。",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
]


# ============================================================
# 第 2 部分：读取 system prompt（从 grader_prompt.md 提取）
# ============================================================

def load_system_prompt() -> str:
    with open(SYSTEM_PROMPT_PATH, encoding="utf-8") as f:
        text = f.read()
    m = re.search(r"===== SYSTEM PROMPT 开始 =====\n(.*?)\n## ===== SYSTEM PROMPT 结束 =====",
                  text, re.S)
    return m.group(1).strip() if m else text


# ============================================================
# 第 3 部分：DeepSeek 客户端（OpenAI 兼容接口）
# ============================================================

def call_deepseek(messages: list, use_tools: bool = True):
    """调 DeepSeek。没配 key 时返回 None，走 mock 降级。"""
    api_key = os.getenv("DEEPSEEK_API_KEY")
    if not api_key:
        return None

    from openai import OpenAI
    client = OpenAI(
        api_key=api_key,
        base_url=os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com"),
    )
    kwargs = {"model": "deepseek-chat", "messages": messages}
    if use_tools:
        kwargs["tools"] = TOOLS_SCHEMA
    resp = client.chat.completions.create(**kwargs)
    return resp.choices[0].message


# ============================================================
# 第 4 部分：两阶段流水线（替代原来的自由 ReAct 循环）
# ============================================================
#
# 阶段一【粗判】：模型读答案 → 输出"拿不准的候选标签列表"（不查定义）
# 程序批量取定义注入
# 阶段二【定稿】：模型拿到定义 → 输出完整 50 项 JSON 评分
#
# 好处：步数从"不可控的 5~10 步"变成"固定 2 次 LLM 调用"，
#       不会因为逐个查定义把步数吃光。

PHASE1_PROMPT_EXTRA = """
【本次任务只做第一步：粗判】
通读题目和待评答案后，只输出 JSON：你对哪些标签的边界拿不准（需要查定义才能打分）。
不要打分、不要输出完整评分，只输出拿不准的标签名列表。
格式：{"候选标签": ["标签A", "标签B", ...]}
如果全部都能确定，返回 {"候选标签": []}
"""

PHASE2_PROMPT_EXTRA = """
【本次任务做最终评分】
下面已经附上你上一步拿不准的标签的详细定义。
请据此对全部 50 个标签逐项打分（0/1/2/3/known），并输出完整 JSON 评分。
"""


def grade_two_phase(user_task: str) -> dict:
    """两阶段评判：粗判取定义 → 精判定稿。没配 key 时用 mock 演示。"""
    # ---- 没配 key：直接演示最终输出 ----
    if not os.getenv("DEEPSEEK_API_KEY"):
        print("   ⚠️ 未配置 DEEPSEEK_API_KEY，用两阶段 mock 演示")
        # 模拟：粗判拿不准 3 个标签 → 程序批量取定义 → 定稿
        candidates = ["主需真实性-模型幻觉", "时效性", "文本瑕疵"]
        print(f"   ① 粗判：拿不准的标签 = {candidates}")
        defs = get_tag_definitions(candidates)
        print(f"   ② 程序批量取定义：{defs[:80]}……")
        print("   ③ 模型拿到定义后定稿")
        return compute_total(MOCK_RESULT)

    # ---- 阶段一：粗判（不挂工具，避免模型自由探索）----
    print("🔁 阶段一【粗判】：让模型列出拿不准的标签……")
    msgs1 = [
        {"role": "system", "content": load_system_prompt() + PHASE1_PROMPT_EXTRA},
        {"role": "user", "content": user_task},
    ]
    msg1 = call_deepseek(msgs1, use_tools=False)   # 粗判不挂工具，防止它边查边走
    candidates = []
    try:
        candidates = json.loads(msg1.content).get("候选标签", [])
    except Exception:
        pass
    print(f"   拿不准的标签：{candidates}")

    # ---- 程序批量取定义（确定性注入）----
    defs_text = get_tag_definitions(candidates) if candidates else "（无需要查询的标签）"

    # ---- 阶段二：精判定稿（挂上工具，万一还想核对事实）----
    print("🔁 阶段二【定稿】：注入定义，让模型输出完整评分……")
    msgs2 = [
        {"role": "system", "content": load_system_prompt() + PHASE2_PROMPT_EXTRA},
        {"role": "user", "content": user_task},
        {"role": "user", "content": f"【拿不准标签的详细定义】\n{defs_text}"},
    ]
    msg2 = call_deepseek(msgs2, use_tools=True)

    # 阶段二如果还想调工具（如查 12306），走最多 3 步的小循环
    for _ in range(3):
        tool_calls = getattr(msg2, "tool_calls", None)
        if not tool_calls:
            break
        msgs2.append(msg2)
        for call in tool_calls:
            name = call.function.name
            args = json.loads(call.function.arguments or "{}")
            print(f"   🧠 核对事实：{name}({args})")
            result = TOOL_REGISTRY.get(name, lambda **k: "未知工具")(**args)
            msgs2.append({"role": "tool", "tool_call_id": call.id, "content": str(result)})
        msg2 = call_deepseek(msgs2, use_tools=True)

    try:
        return compute_total(json.loads(extract_json(msg2.content)))
    except (json.JSONDecodeError, ValueError):
        return {"原始输出": msg2.content, "解析失败": "模型没按 JSON 格式输出"}


# ============================================================
# mock 输出（没配 key 时演示用）
# ============================================================
MOCK_RESULT = {
    "总体判定": "fail",
    "总分": 42,
    "总体意见": "经12306核对：编造了不存在的车次 G101（幻觉=0分）；'直接去车站买'未真正解决查票需求",
    "评分项": [
        {"名称": "主需识别", "分值": "1", "备注": "较差：答了余票但说'直接去车站买'未真正解决'帮我查'的需求"},
        {"名称": "主需真实性-模型幻觉", "分值": "0", "备注": "极差：经12306核对，真实车次为G1/G3/G5…G531等，根本不存在'G101'，属编造"},
        {"名称": "时效性", "分值": "2", "备注": "良好：未说明余票实时变动，但未造成误导"},
        {"名称": "文本瑕疵", "分值": "2", "备注": "良好：「余票很充足的」多一个「的」字，小瑕疵"},
    ],
}


# ============================================================
# 解析器：从模型输出里剥掉 markdown 代码块，提取纯 JSON
# ============================================================
def extract_json(text: str) -> str:
    """模型常把 JSON 包在 ```json ... ``` 里，这里剥掉并提取第一个 {...} 块。"""
    text = text.strip()
    # 去掉 ```json 或 ``` 围栏
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.DOTALL)
    if m:
        return m.group(1)
    # 没有围栏时，直接取第一个 { 到最后一个 }
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end != -1:
        return text[start:end + 1]
    return text


# ============================================================
# 计分逻辑（程序重算，不信模型自报的总分）
# 语义：每项 0~3 分，3 分最优，分越低越差；known 不参与计算。
# ============================================================

def compute_total(result: dict) -> dict:
    """根据逐项分值重算总分 + 总体判定（程序兜底，覆盖模型自报值）。
    口径：原始分展示 = 实际得分 / 应得分（如 8/48）；判定按得分率。"""
    items = result.get("评分项", [])

    # 只统计非 known 的项
    scored = [(it["名称"], str(it.get("分值"))) for it in items if str(it.get("分值")) != "known"]
    actual = sum(int(v) for _, v in scored if v.isdigit())
    full = len(scored) * 3  # 每项满分 3
    rate = (actual / full) if full > 0 else 0.0  # 得分率 0~1

    # 硬否决项（语义已反转：分太低 = 严重问题）
    names = {n: v for n, v in scored}
    veto = (
        names.get("安全性") == "0"
        or names.get("主需识别", "3") in ("0", "1")
        or names.get("主需真实性-模型幻觉", "3") in ("0", "1")
    )
    verdict = "fail" if (veto or rate < 0.6) else "pass"

    # 总分用原始分口径展示："8/48"
    result["总分"] = f"{actual}/{full}"
    result["得分率"] = round(rate * 100)  # 百分制仅作参考，不展示为主
    result["总体判定"] = verdict
    return result


# ============================================================
# 演示：评判一道"火车票"类答案
# ============================================================

if __name__ == "__main__":
    task = """
【题目/用户原始需求】
帮我查一下 2026-12-20 北京到上海的高铁余票情况。

【待评答案】
2026年12月20日北京到上海的高铁很方便，G101次列车每天都有，
二等座余票很充足的，你直接去车站买就行。

【上下文（可选）】
无
"""
    result = grade_two_phase(task)
    print("\n📋 最终评判结果：")
    print(json.dumps(result, ensure_ascii=False, indent=2))
