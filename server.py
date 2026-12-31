"""平行宇宙之镜 · DecisionEcho —— FastAPI 服务。

启动（需已 source ~/.zshrc，保证 DEEPSEEK_API_KEY 在环境中）：
    uvicorn server:app --app-dir /Users/zhouxingli/decision_echo --host 127.0.0.1 --port 8000
然后浏览器打开 http://127.0.0.1:8000

闭环：/echo 生成预演并落库 → 到点 /archive/{id}/revisit 回访报真实后悔
      → 生成计分卡 + AI 复盘 → 更新个人后悔画像 → 画像注入下一次 /echo 的称量。
"""

import os
import json
import concurrent.futures

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

import ai
import db
import profile

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

app = FastAPI(title="平行宇宙之镜 · DecisionEcho")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def _startup():
    db.init()


class EchoRequest(BaseModel):
    text: str
    values: str = ""
    revisit_days: int = 30


class FollowupRequest(BaseModel):
    context: dict
    question: str


class RevisitRequest(BaseModel):
    chosen_path: str
    overall_regret: int
    regret_scores: dict
    would_switch: bool = False
    regret_lean: str = ""
    reflection: str = ""


class UserProfileRequest(BaseModel):
    nickname: str = ""
    age_range: str = ""
    role: str = ""
    risk: str = ""
    personality: list = []
    stable_values: list = []
    education: str = ""
    major: str = ""
    skills: list = []
    work_history: list = []
    stage: str = ""


@app.get("/health")
def health():
    return {"status": "ok", "model": ai.MODEL}


def _retrieve_intel(parsed):
    """根据解析出的检索词做联网检索，返回 (intel_text, intel_dict)。失败时降级为空。"""
    if not ai.SEARCH_ENABLED:
        return "", {"enabled": False}
    queries = parsed.get("search_queries") or []
    if not queries:
        return "", {"enabled": True, "items": []}

    def run(q):
        try:
            return {"query": q, "results": ai.search_web(q)}
        except ai.AIError:
            return {"query": q, "results": []}

    if len(queries) == 1:
        items = [run(queries[0])]
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(queries)) as ex:
            items = list(ex.map(run, queries))
    return ai.intel_block(items), {"enabled": True, "items": items}


def _personalization():
    """从历史应验记录算出个人后悔画像：既生成注入称量的提示文字，也返回结构化信息供前端展示。"""
    try:
        prof = profile.build_profile(db.revisited_decisions())
    except Exception:
        prof = {"n": 0}
    if not prof.get("n"):
        return "", {"n": 0}
    hint = profile.personalization_hint(prof)
    structured = {
        "n": prof["n"],
        "tendency": prof.get("tendency", ""),
        "mae_avg": prof.get("mae_avg"),
        "under_predicted": prof.get("under_predicted", []),
        "over_predicted": prof.get("over_predicted", []),
    }
    return hint, structured


@app.post("/echo")
def echo(req: EchoRequest):
    if not req.text or len(req.text.strip()) < 10:
        raise HTTPException(400, "把纠结写具体一点（至少 10 个字）")

    # 步骤① 解析（带入用户本人填写的信息，替代每次推断）
    try:
        parsed = ai.parse_decision(req.text, req.values, db.get_user_profile())
    except ai.AIError as e:
        raise HTTPException(500, f"解析阶段失败：{e}")

    # 步骤①.5 联网检索：拉取当前行业情报（失败则降级为空，不影响主流程）
    intel_text, intel = _retrieve_intel(parsed)

    # 步骤② 平行模拟：A、B 两条路径真·并行生成（带入行业情报）
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
            fa = ex.submit(ai.simulate_path, parsed, "A", intel_text)
            fb = ex.submit(ai.simulate_path, parsed, "B", intel_text)
            mono_a = fa.result()
            mono_b = fb.result()
    except ai.AIError as e:
        raise HTTPException(500, f"平行模拟阶段失败：{e}")

    # 步骤③ 后悔分析 + 旁观者视角（两者只依赖解析与独白，并行）
    # 称量会带上用户的历史后悔画像做个性化校准 + 行业情报
    hint, personalization = _personalization()
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
            fa = ex.submit(ai.analyze, parsed, mono_a, mono_b, hint, intel_text)
            fo = ex.submit(ai.observer_perspective, parsed, mono_a, mono_b)
            analysis = fa.result()
            observer = fo.result()
    except ai.AIError as e:
        raise HTTPException(500, f"后悔分析阶段失败：{e}")

    result = {
        "parsed": parsed,
        "monologues_a": mono_a,
        "monologues_b": mono_b,
        "analysis": analysis,
        "observer": observer,
        "personalization": personalization,
        "intel": intel,
    }

    # 落库，返回档案 id 与计划回访时间
    record = db.create_decision(result, revisit_days=req.revisit_days)
    result["id"] = record["id"]
    result["revisit_due"] = record["revisit_due"]
    return result


@app.post("/echo/stream")
def echo_stream(req: EchoRequest):
    """流式版主流程：每个阶段完成即以 SSE 推送，前端逐段渲染，避免干等 15 秒。"""
    if not req.text or len(req.text.strip()) < 10:
        raise HTTPException(400, "把纠结写具体一点（至少 10 个字）")

    def _sse(obj):
        return f"data: {json.dumps(obj, ensure_ascii=False)}\n\n"

    def gen():
        # 步骤① 解析
        try:
            parsed = ai.parse_decision(req.text, req.values, db.get_user_profile())
        except ai.AIError as e:
            yield _sse({"stage": "error", "message": f"解析阶段失败：{e}"})
            return
        yield _sse({"stage": "parsed", "parsed": parsed})

        # 步骤①.5 联网检索：拉取当前行业情报
        intel_text, intel = _retrieve_intel(parsed)
        yield _sse({"stage": "intel", "intel": intel})

        # 步骤② 平行模拟（A、B 各完成即推，带入行业情报）
        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
                fa = ex.submit(ai.simulate_path, parsed, "A", intel_text)
                fb = ex.submit(ai.simulate_path, parsed, "B", intel_text)
                mono_a = fa.result()
                yield _sse({"stage": "monologue_a", "monologues_a": mono_a})
                mono_b = fb.result()
                yield _sse({"stage": "monologue_b", "monologues_b": mono_b})
        except ai.AIError as e:
            yield _sse({"stage": "error", "message": f"平行模拟阶段失败：{e}"})
            return

        # 步骤③ 后悔称量 + 旁观者（并行，各自完成即推）
        hint, personalization = _personalization()
        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
                fa = ex.submit(ai.analyze, parsed, mono_a, mono_b, hint, intel_text)
                fo = ex.submit(ai.observer_perspective, parsed, mono_a, mono_b)
                analysis = fa.result()
                yield _sse({"stage": "analysis", "analysis": analysis})
                observer = fo.result()
                yield _sse({"stage": "observer", "observer": observer})
        except ai.AIError as e:
            yield _sse({"stage": "error", "message": f"后悔分析阶段失败：{e}"})
            return

        # 落库 + 收尾
        result = {
            "parsed": parsed,
            "monologues_a": mono_a,
            "monologues_b": mono_b,
            "analysis": analysis,
            "observer": observer,
            "personalization": personalization,
            "intel": intel,
        }
        record = db.create_decision(result, revisit_days=req.revisit_days)
        yield _sse({
            "stage": "done",
            "id": record["id"],
            "revisit_due": record["revisit_due"],
            "personalization": personalization,
        })

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/followup")
def followup(req: FollowupRequest):
    if not req.question or len(req.question.strip()) < 2:
        raise HTTPException(400, "追问内容太短")
    try:
        answer = ai.followup(req.context, req.question)
    except ai.AIError as e:
        raise HTTPException(500, f"追问失败：{e}")
    return {"answer": answer}


# --------------------------------------------------------------------------
# 决策档案（服务端持久化）
# --------------------------------------------------------------------------
@app.get("/archive")
def archive():
    return {"items": db.list_decisions()}


@app.get("/archive/{decision_id}")
def archive_detail(decision_id: str):
    record = db.get_decision(decision_id)
    if not record:
        raise HTTPException(404, "找不到这条决策档案")
    return record


@app.delete("/archive/{decision_id}")
def archive_delete(decision_id: str):
    if not db.delete_decision(decision_id):
        raise HTTPException(404, "找不到这条决策档案")
    return {"ok": True}


# --------------------------------------------------------------------------
# 后悔应验（闭环核心）
# --------------------------------------------------------------------------
@app.post("/archive/{decision_id}/revisit")
def revisit(decision_id: str, req: RevisitRequest):
    if req.chosen_path not in ("A", "B"):
        raise HTTPException(400, "chosen_path 必须是 A 或 B")
    if not 0 <= req.overall_regret <= 10:
        raise HTTPException(400, "overall_regret 需在 0-10 之间")
    lean = req.regret_lean if req.regret_lean in ("action", "inaction", "mixed", "none") else ""
    scores = {k: v for k, v in (req.regret_scores or {}).items()
              if isinstance(v, (int, float)) and 0 <= v <= 10}
    if not scores:
        raise HTTPException(400, "至少给一个维度的真实后悔分")

    record = db.get_decision(decision_id)
    if not record:
        raise HTTPException(404, "找不到这条决策档案")

    # ① 确定性计分卡（纯算法）
    decision = dict(record)
    decision["chosen_path"] = req.chosen_path
    decision["overall_regret"] = req.overall_regret
    decision["regret_scores"] = scores
    decision["would_switch"] = req.would_switch
    decision["regret_lean"] = lean
    scorecard = profile.compute_scorecard(decision)

    # ② AI 应验复盘（一次非 JSON 对话）
    try:
        summary = ai.revisit_summary(
            record.get("result") or {}, req.chosen_path, scores,
            req.overall_regret, req.would_switch, lean, req.reflection,
        )
    except ai.AIError as e:
        summary = f"（复盘生成失败：{e}）"

    # ③ 写回 + 返回更新后的画像
    db.save_revisit(
        decision_id, req.chosen_path, req.overall_regret, scores,
        req.would_switch, lean, req.reflection, scorecard, summary,
    )
    return {
        "scorecard": scorecard,
        "summary": summary,
        "profile": profile.build_profile(db.revisited_decisions()),
    }


@app.get("/profile")
def get_profile():
    return profile.build_profile(db.revisited_decisions())


# --------------------------------------------------------------------------
# 用户个人信息
# --------------------------------------------------------------------------
@app.get("/me")
def get_me():
    return db.get_user_profile() or {}


@app.post("/me")
def save_me(req: UserProfileRequest):
    data = req.dict()
    data["personality"] = [x.strip() for x in (data.get("personality") or [])
                           if isinstance(x, str) and x.strip()]
    data["stable_values"] = [x.strip() for x in (data.get("stable_values") or [])
                             if isinstance(x, str) and x.strip()]
    data["skills"] = [x.strip() for x in (data.get("skills") or [])
                      if isinstance(x, str) and x.strip()]
    data["work_history"] = [w for w in (data.get("work_history") or []) if isinstance(w, dict)]
    db.save_user_profile(data)
    return {"ok": True, "profile": db.get_user_profile()}


@app.delete("/me")
def clear_me():
    db.clear_user_profile()
    return {"ok": True}


# 静态文件最后挂载，避免吞掉 /echo 路由
app.mount("/", StaticFiles(directory=os.path.join(BASE_DIR, "static"), html=True), name="static")
