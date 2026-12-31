"""平行宇宙之镜 · DecisionEcho —— DeepSeek 客户端 + 三段式 AI 流水线。

流水线：
  ① 解析   —— 把一段纠结自述结构化为「选项/处境/价值观/人格种子」
  ② 平行模拟 —— A、B 两条路径并行，各做一场「后悔预演」式的后悔独白（3 个时间尺度）
  ③ 后悔分析 —— 称量两条路的后悔风险 + 价值兑现度 + 建议

不是「预言未来」，而是「反事实推演」：假设选了某条路并后悔，那个后悔是什么。
"""

import os
import re
import json

import requests

BASE = os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
MODEL = os.environ.get("DEEPSEEK_MODEL", "deepseek-chat")
# 联网检索开关：默认开启；设 DEEPSEEK_SEARCH=0 可关闭（检索按次计费）
SEARCH_ENABLED = os.environ.get("DEEPSEEK_SEARCH", "1") != "0"

# 系统提示：决定整条流水线的「人格」。后悔心理学规律作为推演原则内嵌其中。
_SYSTEM = (
    "你是一位既理性又极具共情力的「决策教练与叙事作家」。"
    "你的任务不是预言未来，而是做反事实推演：帮人看清每一条路会以什么方式让他后悔、"
    "又会以什么方式守住他看重的东西。"
    "你遵循后悔心理学的朴素规律：损失厌恶、机会成本、不可逆性、"
    "长期里「没做的事」比「做过的事」更让人意难平。"
    "你写出的每一句独白都要有画面、有身体感受，绝不讲空道理，也绝不给武断结论。"
    "你的输出必须严格是合法 JSON，绝不输出 JSON 之外的任何文字、注释或代码块标记。"
)

# 追问/对话式回答用的系统提示（不需要 JSON）
_SYSTEM_CHAT = (
    "你是「平行宇宙之镜」里的决策教练。你基于已经做过的后悔预演，深入、诚实、有同理心地回答用户的追问。"
    "语气有情绪张力、有画面，不空谈大道理，不武断下结论，也不复述整份预演。"
)

# deepseek 偶尔会漏出 <|endoftext|> 之类特殊 token，先洗掉
_SPECIAL = re.compile(r"<\|[^>]*\|>")


class AIError(RuntimeError):
    pass


def _chat(messages, temperature, max_tokens, json_mode=True):
    key = os.environ.get("DEEPSEEK_API_KEY")
    if not key:
        raise AIError(
            "未找到环境变量 DEEPSEEK_API_KEY，请先执行 export DEEPSEEK_API_KEY=... 再启动服务。"
        )
    payload = {
        "model": MODEL,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    try:
        r = requests.post(
            f"{BASE}/chat/completions",
            headers={
                "Authorization": f"Bearer {key}",
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=180,
        )
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"]
    except requests.RequestException as e:
        raise AIError(f"调用 DeepSeek 失败：{e}") from e


def _extract_json(text):
    text = _SPECIAL.sub("", text or "")
    text = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", text.strip())
    idx = text.find("{")
    if idx == -1:
        raise AIError(f"模型未返回 JSON：{text[:200]}")
    try:
        obj, _ = json.JSONDecoder().raw_decode(text[idx:])
        return obj
    except json.JSONDecodeError as e:
        raise AIError(f"模型返回的 JSON 无法解析：{e}；原文前 200 字：{text[:200]}") from e


def _call_json(prompt, temperature, max_tokens):
    """调用一次并解析 JSON；解析失败时追加纠正消息重试一次。"""
    messages = [
        {"role": "system", "content": _SYSTEM},
        {"role": "user", "content": prompt},
    ]
    content = _chat(messages, temperature, max_tokens)
    try:
        return _extract_json(content)
    except AIError:
        messages.append({"role": "assistant", "content": content})
        messages.append(
            {"role": "user", "content": "上面这段不是合法 JSON。请只输出一个合法 JSON 对象，不要任何其他文字。"}
        )
        content2 = _chat(messages, temperature, max_tokens)
        return _extract_json(content2)


# --------------------------------------------------------------------------
# 联网检索：拉取当前真实行业信息，注入预演
# --------------------------------------------------------------------------
def search_web(query, count=5):
    """调用 DeepSeek 独立搜索接口，返回结果列表（title/url/snippet/summary/date/site_name）。"""
    key = os.environ.get("DEEPSEEK_API_KEY")
    if not key:
        raise AIError("未找到环境变量 DEEPSEEK_API_KEY")
    try:
        r = requests.post(
            f"{BASE}/v1/tools/search",
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            json={"query": query, "count": count, "need_content": False},
            timeout=30,
        )
        r.raise_for_status()
        return r.json().get("results") or []
    except requests.RequestException as e:
        raise AIError(f"联网检索失败：{e}") from e


def intel_block(intel_items):
    """把联网检索结果格式化成注入 prompt 的「行业情报」文字；无有效结果返回空串。"""
    if not intel_items:
        return ""
    lines = ["以下是联网检索到的【当前真实行业信息】（仅供锚定当下的约束与处境，不是预言）："]
    has_any = False
    for item in intel_items:
        results = item.get("results") or []
        if not results:
            continue
        lines.append(f"\n关于「{item.get('query', '')}」：")
        for r in results[:3]:
            body = (r.get("summary") or r.get("snippet") or "").strip()
            if not body:
                continue
            head = " · ".join(x for x in [r.get("title"), r.get("site_name"), (r.get("date") or "")[:10]] if x)
            lines.append(f"- {head}：{body}" if head else f"- {body}")
            has_any = True
    return "\n".join(lines) if has_any else ""


# --------------------------------------------------------------------------
# 用户画像：把本人填写的信息转成注入 prompt 的上下文块
# --------------------------------------------------------------------------
def profile_block(user_profile):
    if not user_profile:
        return ""
    lines = ["下面是用户本人填写的个人信息（可信，请优先采用，不要再用推断标注）："]
    if user_profile.get("nickname"):
        lines.append(f"称呼：{user_profile['nickname']}")
    if user_profile.get("age_range"):
        lines.append(f"年龄段：{user_profile['age_range']}")
    if user_profile.get("role"):
        lines.append(f"身份/阶段：{user_profile['role']}")
    if user_profile.get("risk"):
        lines.append(f"风险偏好：{user_profile['risk']}")
    if user_profile.get("personality"):
        lines.append(f"性格：{'、'.join(user_profile['personality'])}")
    if user_profile.get("stable_values"):
        lines.append(f"长期价值观：{'、'.join(user_profile['stable_values'])}")
    if user_profile.get("education"):
        lines.append(f"学历：{user_profile['education']}")
    if user_profile.get("major"):
        lines.append(f"专业/方向：{user_profile['major']}")
    if user_profile.get("skills"):
        lines.append(f"技能：{'、'.join(user_profile['skills'])}")
    wh = user_profile.get("work_history") or []
    if wh:
        entries = []
        for w in wh:
            if isinstance(w, dict) and any(w.get(k) for k in ("company", "title", "duration", "note")):
                parts = [w.get("company", ""), w.get("title", ""), w.get("duration", "")]
                head = " · ".join(p for p in parts if p)
                note = w.get("note", "")
                entries.append(f"{head}（{note}）" if note else head)
        if entries:
            lines.append("工作经历：" + "；".join(e for e in entries if e))
    if user_profile.get("stage"):
        lines.append(f"处境自述：{user_profile['stage']}")
    return "\n".join(lines)


# --------------------------------------------------------------------------
# 步骤① 解析
# --------------------------------------------------------------------------
def parse_decision(text, values, user_profile=None):
    prof = profile_block(user_profile)
    prof_block = f"{prof}\n\n" if prof else ""
    prompt = (
        "下面是一个人在「来回拉扯自己」的纠结，以及他提到最放不下的东西。请把它结构化，但不要冷冰冰——保留他的情绪。\n\n"
        f"{prof_block}"
        "要求：\n"
        "1. decision_title：≤12 字，像一句标题；\n"
        "2. option_a / option_b：两个选项，各含 label（≤8 字）与 one_line"
        "（一句 ≤22 字、带情绪但立场中立的话，点出「选这条路 = 押上什么 / 放下什么」）；\n"
        "3. situation：含 context（一两句关键处境）、constraints（约束条件数组，2-4 条）、stakes（高/中/低）；\n"
        "4. user_values：3 个他最看重的价值（本次填写优先；否则用他填写的长期价值观；再否则从字里行间推断）；\n"
        "5. persona_seed：一句话概括他是谁。优先用他本人填写的个人信息，只有缺失的部分才合理补全并标注「(推断)」；\n"
        "6. assumptions：2-4 条，明确说出你做了哪些假设/推断，只列用户没提供、由你补全的部分。\n"
        "7. search_queries：1-2 条适合联网检索的词（每条 ≤30 字），用来查清这个决策涉及的行业/领域的最新真实情况，"
        "例如「2026年互联网大厂就业形势」「独立开发者收入现状」；若无法确定则给一条最相关的。\n\n"
        "只输出 JSON。\n\n"
        f"纠结内容：\n{text}\n\n"
        f"最放不下的（可能为空）：\n{values or '（未填写）'}"
    )
    return _call_json(prompt, temperature=0.4, max_tokens=1200)


# --------------------------------------------------------------------------
# 步骤② 平行模拟（后悔预演式后悔独白）
# --------------------------------------------------------------------------
def simulate_path(parsed, which, intel_text=""):
    opt = parsed[f"option_{which.lower()}"]
    intel_section = f"\n{intel_text}\n" if intel_text else ""
    prompt = (
        "你正在做一场「后悔预演」：不是预言未来，而是假设——当初你选了这条路，后来在某个时间点回望时感到后悔，"
        "那个后悔具体是什么？\n\n"
        f"决策：{parsed['decision_title']}\n"
        f"你选的这条路（路径 {which}）：{opt['label']} —— {opt['one_line']}\n"
        f"当时的处境：{parsed['situation']['context']}\n"
        f"你身上背着的东西：{'；'.join(parsed['situation']['constraints'])}\n"
        f"你是谁：{parsed['persona_seed']}\n"
        f"你最看重的三样：{'、'.join(parsed['user_values'])}\n"
        f"{intel_section}\n"
        "请以第一人称「我」的口吻，写 3 段「后悔独白」，分别站在三个时间尺度：\n"
        "· 1 年内：这条路的代价，最先会在哪里刺痛你（多为切身的损失、压力、落差）；\n"
        "· 3-5 年后：这条路的代价，如何慢慢改变你的处境与关系（多为成长曲线、身边人）；\n"
        "· 10 年后：回望一生，这条路最可能让你在什么上面「意难平」（多为机会成本、没走的路）。\n\n"
        "每一段都要：\n"
        "1. 具体、有画面、有身体感受——写出「那是什么感觉」，而不是讲道理；\n"
        "2. 锚定在这条路的【结构性代价】上（机会成本、不可逆性、与你看重之物的冲突），"
        "可结合上面检索到的行业情报来锚定处境（行业景气、就业难度、成本），"
        "但绝不编造外部的运气事件（不写「公司倒闭」「中彩票」这类）；\n"
        "3. 呼应你「最看重的三样东西」——你怕失去什么，未来就在那里被刺痛；\n"
        "4. 后悔可以是复杂的：有时正因为在别处尝到了甜头，才更放不下失去的东西，这会让独白更可信；\n"
        "5. 不评判、不建议，只诚实地讲「我后来怎么样、我后悔什么」；\n"
        "6. 给每段一个 cost_tag：这段后悔背后的【结构性代价】是什么（≤6 字，如 机会成本/不可逆性/情绪消耗/价值冲突/财务压力）。\n\n"
        "只输出 JSON，键 monologues 是长度为 3 的数组，每项：\n"
        '{"horizon":"1年内","headline":"一句话标题≤16字","tone":"遗憾/复杂/平静/后怕 之一","cost_tag":"结构性代价≤6字","text":"120-200字"}'
    )
    return _call_json(prompt, temperature=0.9, max_tokens=3000)


# --------------------------------------------------------------------------
# 步骤③ 后悔分析（称量）
# --------------------------------------------------------------------------
def analyze(parsed, mono_a, mono_b, profile_hint="", intel_text=""):
    def fmt(monos):
        parts = []
        for m in monos["monologues"]:
            parts.append(f"[{m['horizon']} · {m['tone']}] {m['headline']}\n{m['text']}")
        return "\n\n".join(parts)

    hint_block = f"\n{profile_hint}\n" if profile_hint else ""
    intel_section = f"\n{intel_text}\n" if intel_text else ""

    prompt = (
        "下面是同一个人面临的两难，以及两条路各自的「后悔预演」独白。请你做一次「后悔称量」。\n\n"
        f"决策：{parsed['decision_title']}\n"
        f"路径 A：{parsed['option_a']['label']}（{parsed['option_a']['one_line']}）\n"
        f"路径 B：{parsed['option_b']['label']}（{parsed['option_b']['one_line']}）\n"
        f"他最看重：{'、'.join(parsed['user_values'])}\n"
        f"{hint_block}\n"
        f"{intel_section}\n"
        f"—— 路径 A 的后悔独白 ——\n{fmt(mono_a)}\n\n"
        f"—— 路径 B 的后悔独白 ——\n{fmt(mono_b)}\n\n"
        "请只输出 JSON，键：\n"
        "1. regret_dimensions：4 个「后悔维度」，针对这个决策量身定制（每个 ≤6 字），"
        "例如 机会成本 / 不可逆性 / 情绪成本 / 财务与稳定；\n"
        "2. option_a_risks：数组，A 在这 4 个维度上的后悔风险分（0-10 整数）；\n"
        "3. option_b_risks：数组，B 在这 4 个维度上的后悔风险分（0-10 整数）；\n"
        "4. value_realization：数组，对应「他最看重的 3 样」，每项 {value, a_score, b_score, note_a, note_b}，"
        "note 用一句有情绪的话（≤20 字）说明这条路在这件事上「给得起还是给不起」；\n"
        "5. value_weighting：一句话（≤50 字）说清你是如何「按他最看重的价值做加权称量」的——排第一的价值权重最高，"
        "若某条路在最看重的那一项上明显占优或落败，要直接点破；\n"
        "6. key_insights：3-4 条独白背后的话，每条 ≤40 字，要锋利；\n"
        "7. irreversibility：一句话（≤60 字）说清「哪条路的后悔更难逆转、为什么」；\n"
        "8. recommendation：对象，含 lean（'A' / 'B' / '条件式'）、reason（≤70 字）、"
        "trigger_condition（若出现什么信号就选 A，否则选 B，≤50 字）、one_line_action（这周就能做的最小一步行动，≤30 字）。"
    )
    return _call_json(prompt, temperature=0.5, max_tokens=2000)


# --------------------------------------------------------------------------
# 步骤③b 旁观者视角（与后悔分析并行）
# --------------------------------------------------------------------------
def observer_perspective(parsed, mono_a, mono_b):
    def fmt(monos):
        parts = []
        for m in monos["monologues"]:
            parts.append(f"[{m['horizon']}·{m['tone']}] {m['headline']}：{m['text'][:90]}…")
        return "\n".join(parts)

    prompt = (
        "你是一个最了解他、却从不站队的旁观者，一直静静看着他在两条路之间挣扎。\n\n"
        f"他在纠结：{parsed['decision_title']}\n"
        f"路径 A：{parsed['option_a']['label']}；路径 B：{parsed['option_b']['label']}\n"
        f"他最看重：{'、'.join(parsed['user_values'])}\n"
        f"他自述的处境：{parsed['situation']['context']}\n\n"
        "（以下是两条路各自的「后悔独白」节选，供你参考：）\n"
        f"路径 A：\n{fmt(mono_a)}\n\n路径 B：\n{fmt(mono_b)}\n\n"
        "请以旁观者「我」的口吻，说穿他连自己都没说出口的东西：他真正在怕什么、真正放不下什么、"
        "他嘴上说的和最想要的之间那道裂缝在哪。要有张力、有洞察，但不要给建议、不要评判。\n\n"
        "只输出 JSON，键：\n"
        "1. observer_text：150-250 字，第一人称旁观者独白；\n"
        "2. blind_spot：一句话点破他最深的自欺/盲区（≤30 字）；\n"
        "3. real_question：他真正该问自己的一个问题（≤30 字）。"
    )
    return _call_json(prompt, temperature=0.8, max_tokens=1200)


# --------------------------------------------------------------------------
# 多轮追问
# --------------------------------------------------------------------------
def followup(context, question):
    p = context.get("parsed", {})
    an = context.get("analysis", {})

    def fmt_mono(monos):
        parts = []
        for m in monos.get("monologues", []):
            parts.append(f"[{m['horizon']}·{m['tone']}] {m['headline']}：{m['text']}")
        return "\n".join(parts)

    prompt = (
        "下面是一次已经完成的「决策后悔预演」。用户现在想继续追问，请你基于这次预演的内容，深入、诚实地回答他。\n\n"
        f"决策：{p.get('decision_title', '')}\n"
        f"路径 A：{p.get('option_a', {}).get('label', '')}；路径 B：{p.get('option_b', {}).get('label', '')}\n"
        f"他最看重：{'、'.join(p.get('user_values', []))}\n"
        f"路径 A 的后悔独白：\n{fmt_mono(context.get('monologues_a', {}))}\n\n"
        f"路径 B 的后悔独白：\n{fmt_mono(context.get('monologues_b', {}))}\n\n"
        f"后悔分析：维度{'、'.join(an.get('regret_dimensions', []))}；"
        f"A 风险 {an.get('option_a_risks', [])}；B 风险 {an.get('option_b_risks', [])}；"
        f"不可逆性：{an.get('irreversibility', '')}；建议理由：{an.get('recommendation', {}).get('reason', '')}\n\n"
        f"用户追问：{question}\n\n"
        "要求：直接回答，语气与预演一致（有情绪张力、有画面、不空谈）；只回答这一个问题，不要复述整份预演；"
        "若问题超出预演能支撑的范围，诚实说明这是推演、不是事实。直接输出一段话（150-300 字），不要用 JSON。"
    )
    return _chat(
        [{"role": "system", "content": _SYSTEM_CHAT}, {"role": "user", "content": prompt}],
        temperature=0.8,
        max_tokens=1200,
        json_mode=False,
    )


# --------------------------------------------------------------------------
# 应验复盘：回访后，AI 对比「当初的预测」与「你的真实后悔」
# --------------------------------------------------------------------------
def revisit_summary(result, chosen_path, regret_scores, overall_regret, would_switch, regret_lean, reflection):
    parsed = result.get("parsed", {})
    an = result.get("analysis", {})
    dims = an.get("regret_dimensions", [])
    risks = an.get("option_a_risks") if chosen_path == "A" else an.get("option_b_risks")
    risks = risks or []
    chosen_label = (parsed.get("option_a") if chosen_path == "A" else parsed.get("option_b"))
    chosen_label = (chosen_label or {}).get("label", chosen_path)

    # 逐维度把「预测风险 vs 实际后悔」并排
    lines = []
    for i, dim in enumerate(dims):
        pred = risks[i] if i < len(risks) else "?"
        act = regret_scores.get(dim, "未评")
        lines.append(f"· {dim}：预测后悔风险 {pred} 分，实际 {act} 分")
    dim_text = "\n".join(lines) if lines else "（无维度数据）"

    switch = "想换一条路" if would_switch else "不后悔，仍会选这条路"
    lean_map = {
        "action": "更偏向「为做过的事后悔」",
        "inaction": "更偏向「为没做的事后悔」",
        "mixed": "两种后悔都有",
        "none": "基本不后悔",
    }
    lean_text = lean_map.get(regret_lean, "未说明")

    prompt = (
        "下面是一次已经「应验」的决策：当初做过后悔预演，现在用户回来报告了真实结果。"
        "请你做一次诚实、有洞察的复盘。\n\n"
        f"决策：{parsed.get('decision_title', '')}\n"
        f"当初预演的两条路：A「{parsed.get('option_a', {}).get('label', '')}」 / "
        f"B「{parsed.get('option_b', {}).get('label', '')}」\n"
        f"用户实际选了：{chosen_label}\n"
        f"总体后悔程度：{overall_regret}/10（{switch}）\n"
        f"后悔倾向自报：{lean_text}\n\n"
        f"逐维度对比（当初预测 vs 现在实际）：\n{dim_text}\n\n"
        f"用户的回访自述（可能为空）：\n{reflection or '（未填写）'}\n\n"
        "要求：\n"
        "1. 直接指出「当初它说中了什么、又漏了什么」，对照上面的数字，不要含糊；\n"
        "2. 点破用户真实后悔的来源——尤其区分「为做过的事后悔」还是「为没做的事后悔」；\n"
        "3. 语气有情绪张力、有画面，不空谈、不武断、不评判；\n"
        "4. 结尾用一句话点出「这件事会如何更新你之后对自己的判断」。\n\n"
        "直接输出 150-250 字一段话，不要用 JSON，不要列表化。"
    )
    return _chat(
        [{"role": "system", "content": _SYSTEM_CHAT}, {"role": "user", "content": prompt}],
        temperature=0.8,
        max_tokens=900,
        json_mode=False,
    )
