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


def _get_station_code(city: str) -> str:
    """把中文站名转成 12306 的 telecode（如 北京→BJP、上海→SHH），带缓存。"""
    global _STATION_CACHE
    if not _STATION_CACHE:
        try:
            import requests
            r = requests.get("https://kyfw.12306.cn/otn/resources/js/framework/station_name.js",
                            headers={"User-Agent": "Mozilla/5.0"}, timeout=15, verify=False)
            # 格式：@bjb|北京北|VAP|beijingbei|bjb|0|...|北京|||@bjd|
            for chunk in r.text.split("@"):
                parts = chunk.split("|")
                if len(parts) >= 3:
                    _STATION_CACHE[parts[1]] = parts[2]  # 中文名 → 代码
        except Exception:
            pass
    return _STATION_CACHE.get(city, city)


_STATION_CACHE = {}


def query_train_tickets(departure: str, arrival: str, date: str) -> str:
    """真实查询 12306 余票。失败时降级返回错误说明，不中断评判。"""
    try:
        import requests
        from requests.packages.urllib3.exceptions import InsecureRequestWarning
        requests.packages.urllib3.disable_warnings(InsecureRequestWarning)

        from_code = _get_station_code(departure)
        to_code = _get_station_code(arrival)

        s = requests.Session()
        s.headers.update({"User-Agent": "Mozilla/5.0"})
        s.get("https://kyfw.12306.cn/otn/leftTicket/init", timeout=15, verify=False)
        r = s.get("https://kyfw.12306.cn/otn/leftTicket/query",
                  params={"leftTicketDTO.train_date": date,
                          "leftTicketDTO.from_station": from_code,
                          "leftTicketDTO.to_station": to_code,
                          "purpose_codes": "ADULT"},
                  timeout=20, verify=False)
        results = r.json().get("data", {}).get("result", [])

        trains = []
        for row in results[:10]:  # 最多取 10 班，防止太长
            f = row.split("|")
            trains.append({
                "车次": f[3], "出发站": f[6], "到达站": f[7],
                "出发时间": f[8], "到达时间": f[9], "历时": f[10],
            })
        return json.dumps({
            "日期": date, "出发": departure, "到达": arrival,
            "查到车次数量": len(results),
            "车次列表(前10)": trains,
            "说明": "这是12306实时数据。若答案声称的车次不在列表中，即为杜撰。"
        }, ensure_ascii=False)
    except Exception as e:
        return json.dumps({"错误": f"12306查询失败：{str(e)[:100]}，请酌情处理"})


def search_web(query: str) -> str:
    """真实联网搜索（DuckDuckGo 免 key）。失败时降级返回错误说明。"""
    try:
        import requests
        r = requests.post("https://html.duckduckgo.com/html/",
                          data={"q": query},
                          headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
        # 提取结果标题 + 摘要（简单解析 HTML）
        import re as _re
        titles = _re.findall(r'result__a[^>]*>([^<]+)<', r.text)
        snippets = _re.findall(r'result__snippet[^>]*>(.*?)</a>', r.text, _re.S)
        clean = [_re.sub(r'<[^>]+>', '', s).strip() for s in snippets[:3]]
        return json.dumps({
            "搜索词": query,
            "结果标题": [t.strip() for t in titles[:3]],
            "结果摘要": clean,
            "说明": "这是联网搜索的真实结果，用于核对时效性/事实。"
        }, ensure_ascii=False)
    except Exception as e:
        return json.dumps({"错误": f"搜索失败：{str(e)[:100]}"})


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


# ============================================================
# 安全计算器（用 ast 解析，不用 eval，防注入）
# ============================================================
import ast as _ast
import operator as _operator

_ARITH_OPS = {
    _ast.Add: _operator.add, _ast.Sub: _operator.sub, _ast.Mult: _operator.mul,
    _ast.Div: _operator.truediv, _ast.Pow: _operator.pow, _ast.Mod: _operator.mod,
    _ast.USub: _operator.neg, _ast.UAdd: _operator.pos,
}


def _safe_eval(node):
    if isinstance(node, _ast.Constant):  # 数字
        if isinstance(node.value, (int, float)):
            return node.value
        raise ValueError("仅支持数字")
    if isinstance(node, _ast.BinOp):       # 二元运算
        return _ARITH_OPS[type(node.op)](_safe_eval(node.left), _safe_eval(node.right))
    if isinstance(node, _ast.UnaryOp):   # 正负号
        return _ARITH_OPS[type(node.op)](_safe_eval(node.operand))
    raise ValueError("仅支持算术表达式")


def calculate(expression: str) -> str:
    """安全计算算术表达式（如 '37.5*(1-0.15)+200'）。
    仅支持 + - * / % ** 和括号，遇到答案声称的计算结果时调用核对。"""
    try:
        node = _ast.parse(expression, mode="eval").body
        result = _safe_eval(node)
        return json.dumps({"表达式": expression, "结果": result}, ensure_ascii=False)
    except Exception as e:
        return json.dumps({"错误": f"无法计算「{expression}」：{str(e)[:80]}"})


# 工具注册表：名字 → 函数
TOOL_REGISTRY = {
    "get_tag_definitions": get_tag_definitions,
    "query_train_tickets": query_train_tickets,
    "search_web": search_web,
    "get_current_datetime": get_current_datetime,
    "calculate": calculate,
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
                        "description": "拿不准的标签名列表，如 ['主需真实性-模型幻觉', '时效性', '计算错误']",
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
    {
        "type": "function",
        "function": {
            "name": "calculate",
            "description": "安全计算算术表达式。当待评答案中声称了计算结果（如'总价375元'、'增长率15%'）时，调用此工具核对是否算错。支持 + - * / % ** 与括号。",
            "parameters": {
                "type": "object",
                "properties": {
                    "expression": {"type": "string", "description": "算术表达式，如 37.5*(1-0.15)+200 或 12*8"}
                },
                "required": ["expression"],
            },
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
请据此对全部 26 个标签逐项打分（0/1/2/3/known），并输出完整 JSON 评分。
"""


def grade_two_phase(user_task: str) -> dict:
    """两阶段评判：粗判取定义 → 精判定稿。没配 key 时用 mock 演示。
    同时收集「评判链路」trace，让结果可追溯：模型说了什么、调了哪个工具、工具返回了什么。"""
    trace = []  # 评判链路：每一步的文字记录

    # ---- 没配 key：直接演示最终输出 ----
    if not os.getenv("DEEPSEEK_API_KEY"):
        print("   ⚠️ 未配置 DEEPSEEK_API_KEY，用两阶段 mock 演示")
        candidates = ["主需真实性-模型幻觉", "时效性", "计算错误"]
        print(f"   ① 粗判：拿不准的标签 = {candidates}")
        defs = get_tag_definitions(candidates)
        print(f"   ② 程序批量取定义：{defs[:80]}……")
        print("   ③ 模型拿到定义后定稿")
        trace.append({"步骤": "①粗判（mock）", "内容": f"拿不准标签：{candidates}"})
        trace.append({"步骤": "②程序批量取定义（mock）", "内容": defs[:300]})
        trace.append({"步骤": "③定稿（mock）", "内容": "已输出最终评分"})
        result = compute_total(MOCK_RESULT)
        result["评判链路"] = trace
        return result

    # ---- 阶段一：粗判（不挂工具，避免模型自由探索）----
    print("🔁 阶段一【粗判】：让模型列出拿不准的标签……")
    msgs1 = [
        {"role": "system", "content": load_system_prompt() + PHASE1_PROMPT_EXTRA},
        {"role": "user", "content": user_task},
    ]
    msg1 = call_deepseek(msgs1, use_tools=False)
    candidates = []
    try:
        candidates = json.loads(msg1.content).get("候选标签", [])
    except Exception:
        pass
    print(f"   拿不准的标签：{candidates}")
    trace.append({"步骤": "①粗判", "模型输出": (msg1.content or "")[:600], "候选标签": candidates})

    # ---- 程序批量取定义（确定性注入）----
    defs_text = get_tag_definitions(candidates) if candidates else "（无需要查询的标签）"
    trace.append({"步骤": "②程序批量取定义", "结果": defs_text[:600]})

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
            trace.append({
                "步骤": "③工具调用",
                "工具": name,
                "参数": args,
                "返回": str(result)[:600],
            })
        msg2 = call_deepseek(msgs2, use_tools=True)

    try:
        result = compute_total(json.loads(extract_json(msg2.content)))
    except (json.JSONDecodeError, ValueError):
        result = {"原始输出": msg2.content, "解析失败": "模型没按 JSON 格式输出"}

    trace.append({"步骤": "④最终输出", "模型输出": (msg2.content or "")[:800]})
    result["评判链路"] = trace
    return result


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
        {"名称": "信息缺失", "分值": "2", "备注": "良好：给出了车次类型，但未提供具体余票数量"},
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
