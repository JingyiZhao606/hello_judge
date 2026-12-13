# -*- coding: utf-8 -*-
"""
手写 Agent Demo：能「查天气 + 算数学」的小 agent（纯 ReAct 循环）

====================================================
这是什么？
====================================================
一个不依赖任何框架（不用 LangChain / LangGraph）的最小 agent。
它的核心就是一个 while 循环，模拟真实 LLM agent 的完整工作闭环：

    用户提问
       │
       ▼
  ① 模型(我们这里用规则模拟) 思考下一步该做什么
       │
       ├── 决定调用工具 ──► 执行工具函数 ──► 把结果喂回来 ──► 回到 ①
       │
       └── 决定直接回答 ──► 输出最终答案（循环结束）

====================================================
真实生产环境里这个循环长什么样？
====================================================
把下面「LLMClient」换成真实 API 调用（OpenAI / Claude）：

    while step < MAX_STEPS:
        resp = client.chat(messages, tools=TOOLS_SCHEMA)   # 模型返回 tool_calls
        if resp 没有 tool_calls:
            print(resp.content); break                     # 模型给出最终答案
        for call in resp.tool_calls:                      # 模型要调用工具
            result = registry[call.name](**call.args)      # 真正执行函数
            messages.append(tool消息, 含 tool_call_id)      # 结果回注给模型
        # 然后带着工具结果再调一次模型…… 如此往复
"""

import re

# ============================================================
# 第 1 部分：定义工具（Tool）
# 每个工具 = 一个普通 Python 函数 + 一段"说明书"
# ============================================================

def get_weather(city: str) -> str:
    """查询某城市的实时天气（这里返回 Mock 数据，离线可跑）。"""
    fake_db = {
        "北京": "晴，6°C，北风 3 级",
        "上海": "阴，10°C，东南风 2 级",
        "广州": "多云，18°C，微风",
        "深圳": "晴，22°C",
        "杭州": "小雨，12°C",
    }
    # 真实项目里，这里换成 requests 调用 Open-Meteo / 和风天气等真实 API
    return fake_db.get(city, f"暂无「{city}」的天气数据（Mock 库目前只内置了 北京/上海/广州/深圳/杭州）")


def calculate(expression: str) -> str:
    """对一个数学表达式求值，例如 '12 * (3 + 5)'。"""
    # 先做符号归一化：把中文/全角符号统一成 Python 能算的写法
    expr = expression.replace("×", "*").replace("÷", "/").replace("^", "**").replace("＝", "=")
    # 只允许出现数字、+-*/() 与小数点，防止恶意代码执行
    if not re.fullmatch(r"[\d\s+\-*/().%]+", expr):
        return f"无法计算：表达式「{expression}」包含不支持的字符"
    try:
        # 注意：eval 在生产环境要谨慎，这里为教学演示直接用
        return f"{expression} = {eval(expr, {'__builtins__': {}}, {})}"
    except Exception as e:
        return f"计算失败：{e}"


# 工具注册表：把"工具名"映射到"真实函数"
# —— 模型说要调 get_weather，我们就从这张表里查到对应函数去执行
TOOL_REGISTRY = {
    "get_weather": get_weather,
    "calculate": calculate,
}

# 给模型看的"工具说明书"（对应真实 API 里的 tools / function schema）
# 关键：description 必须写清楚"什么时候用、输入什么"，
# 描述模糊 → 模型就会选错工具（这是真实 agent 最常见的 bug）
TOOLS_SCHEMA = [
    {
        "name": "get_weather",
        "description": "当用户想查询某个城市的天气/气温时使用。输入 city（城市名，中文）。",
        "args": {"city": "城市名"},
    },
    {
        "name": "calculate",
        "description": "当用户需要做数学计算/四则运算时使用。输入 expression（数学表达式）。",
        "args": {"expression": "数学表达式"},
    },
]


# ============================================================
# 第 2 部分："模拟 LLM" —— 用规则代替真实大模型
# 真实项目里，这个类换成 openai.ChatCompletion.create(...) 即可
# ============================================================

class FakeLLMClient:
    """模拟大模型决策：根据用户输入，决定该调工具还是直接回答。

    真实 LLM 会返回两种之一：
      A) 一个或多个 tool_call（要调用工具）
      B) 一段普通文本答案（表示任务完成）
    这个类用正则把这两种行为模拟出来，让你看懂循环逻辑。
    """

    def decide(self, user_input: str) -> dict:
        # --- 规则 0：已经拿到工具结果了 → 任务完成，收尾输出 ---
        # 真实 agent 里，"是否结束"是由模型自己判断的（没有 tool_calls 就结束）。
        # 这里用"消息以'工具执行结果'开头"来模拟模型识别到任务已完成。
        if user_input.startswith("工具执行结果："):
            result = user_input.replace("工具执行结果：", "").rsplit("。请基于这个结果", 1)[0]
            return {"type": "final_answer", "text": f"根据查询结果：{result}。（这就是最终答案）"}

        # --- 规则 1：识别天气意图 ---
        m_city = re.search(r"(北京|上海|广州|深圳|杭州|[\u4e00-\u9fa5]{2,4})(?:的)?(?:天气|气温|多少度)", user_input)
        if "天气" in user_input or "气温" in user_input:
            city = m_city.group(1) if m_city else user_input.replace("天气", "").replace("气温", "").strip()
            city = re.sub(r"[^\u4e00-\u9fa5]", "", city) or "未知城市"
            return {"type": "tool_call", "tool": "get_weather", "args": {"city": city}}

        # --- 规则 2：识别数学计算意图 ---
        expr = self._extract_math(user_input)
        if expr:
            return {"type": "tool_call", "tool": "calculate", "args": {"expression": expr}}

        # --- 规则 3：都不是 → 直接回答（对话收尾） ---
        return {"type": "final_answer", "text": f"（模拟 LLM）关于「{user_input}」，我没有对应的工具可以调用，这是一个普通问答。"}

    @staticmethod
    def _extract_math(text: str):
        """从自然语言里抠出数学表达式，如 '算一下 12*(3+5)' → '12*(3+5)'"""
        text = text.replace("×", "*").replace("÷", "/").replace("加", "+").replace("减", "-").replace("乘", "*").replace("除", "/")
        m = re.search(r"[\d+\-*/().%\s]+", text)
        if m and re.search(r"\d", m.group()) and re.search(r"[+\-*/]", m.group()):
            return m.group().strip()
        return None


# ============================================================
# 第 3 部分：Agent 核心 —— ReAct 循环（这就是"手搓"的灵魂）
# ============================================================

class SimpleAgent:
    MAX_STEPS = 5   # 护栏：最多循环 5 步，防止无限循环（真实 agent 必备）

    def __init__(self):
        self.llm = FakeLLMClient()
        self.memory = []   # 短期记忆：存放每一步的思考/工具/结果

    def run(self, user_input: str) -> str:
        print(f"\n👤 用户提问：{user_input}\n" + "-" * 50)

        for step in range(1, self.MAX_STEPS + 1):
            print(f"🔁 第 {step} 步：模型正在思考……")

            # ① 模型决策
            decision = self.llm.decide(user_input)

            # ② 分支 A：模型要调用工具
            if decision["type"] == "tool_call":
                tool_name = decision["tool"]
                tool_args = decision["args"]
                print(f"   🧠 决定调用工具：{tool_name}({tool_args})")

                # ③ 从注册表查出函数并执行（真实 agent 也要 try/except 容错）
                try:
                    result = TOOL_REGISTRY[tool_name](**tool_args)
                except Exception as e:
                    result = f"工具执行出错：{e}"

                print(f"   🔧 工具返回：{result}")
                self.memory.append({"step": step, "tool": tool_name, "args": tool_args, "result": result})

                # ④ 关键一步：把工具结果"喂回"给模型，让它继续推理
                #    真实 API 里这里就是 messages.append({"role": "tool", ...})
                user_input = f"工具执行结果：{result}。请基于这个结果继续下一步，或直接给出最终回答。"
                continue

            # ⑤ 分支 B：模型认为任务完成，输出最终答案 → 跳出循环
            print(f"   ✅ 模型给出最终答案")
            return decision["text"]

        return "⚠️ 已达到最大步数，任务未完成（触发护栏）。"


# ============================================================
# 第 4 部分：跑几个例子演示
# ============================================================

if __name__ == "__main__":
    agent = SimpleAgent()

    demos = [
        "北京天气怎么样？",
        "帮我算一下 12 * (3 + 5)",
        "上海的气温是多少？再算一下 (100 - 25) / 3",
        "你好，你是谁？",
    ]

    for q in demos:
        answer = agent.run(q)
        print(f"🤖 最终回答：{answer}\n" + "=" * 50)

    print("\n📚 演示完毕。你可以试着自己改 user_input，或把 FakeLLMClient 换成真实的 OpenAI/Claude 调用。")
