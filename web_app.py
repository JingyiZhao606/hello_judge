# -*- coding: utf-8 -*-
"""
机评 Agent 网页后端
运行：python web_app.py  →  浏览器打开 http://127.0.0.1:8000
"""
import os
from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

import grader_agent as g

app = FastAPI(title="机评 Agent")

# 允许跨域：你的题库站点（traesite.cn）可以调用本机评 API
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],        # 生产环境建议换成具体域名，如 https://xxx.traesite.cn
    allow_methods=["*"],
    allow_headers=["*"],
)


class GradeRequest(BaseModel):
    question: str      # 题目/用户原始需求
    answer: str        # 待评答案


@app.post("/grade")
def grade(req: GradeRequest):
    """评判一道题，返回评分 JSON。"""
    user_task = f"【题目/用户原始需求】\n{req.question}\n\n【待评答案】\n{req.answer}"
    try:
        result = g.grade_two_phase(user_task)
        return JSONResponse(result)
    except Exception as e:
        return JSONResponse({"错误": str(e)}, status_code=500)


@app.get("/")
@app.head("/")
def index():
    return FileResponse(os.path.join(os.path.dirname(__file__), "web", "index.html"))


if __name__ == "__main__":
    import uvicorn
    # 云端（如 Render）会注入 PORT 环境变量；本地开发默认 8000
    port = int(os.getenv("PORT", "8000"))
    host = "0.0.0.0"  # 云端必须监听所有网卡
    uvicorn.run(app, host=host, port=port)
