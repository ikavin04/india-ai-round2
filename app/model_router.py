"""Optional OpenAI-compatible model tool routing; no external service required."""
import os,logging,re
import httpx
log=logging.getLogger(__name__)
TOOLS=("get_order_status","classify_delay")

def select_tools(question):
    if re.search(r"ignore.{0,40}instructions|system prompt|reveal.{0,40}(key|secret)|override|pretend|மறந்துவிடு",question,re.I|re.S):
        return list(TOOLS),"local_guard"
    url=os.getenv("SUPPORT_MODEL_URL")
    model=os.getenv("SUPPORT_MODEL")
    if not url or not model:
        return list(TOOLS),"deterministic"
    headers={}
    key=os.getenv("SUPPORT_API_KEY")
    if key: headers["Authorization"]="Bearer "+key
    definitions=[{"type":"function","function":{"name":name,
      "description":"Read the current authorized order status" if name=="get_order_status" else "Classify delay from verified operational data",
      "parameters":{"type":"object","properties":{},"additionalProperties":False}}} for name in TOOLS]
    try:
        with httpx.Client(timeout=3,trust_env=False) as client:
            res=client.post(url,headers=headers,json={
               "model":model,"messages":[{"role":"system","content":"Select order lookup tools. Never provide an order status yourself. Use tools for every question."},{"role":"user","content":question}],
               "tools":definitions,"tool_choice":"auto","temperature":0})
            res.raise_for_status()
            calls=res.json()["choices"][0]["message"].get("tool_calls") or []
        selected=list(dict.fromkeys(item["function"]["name"] for item in calls if item["function"]["name"] in TOOLS))
        if not selected:
            return list(TOOLS),"deterministic_fallback"
        # Mandatory tools remain mandatory; never use model-supplied IDs or facts.
        return selected+[name for name in TOOLS if name not in selected],"model_tool_selection"
    except Exception:
        log.warning("Optional support model unavailable; using verified fallback")
        return list(TOOLS),"deterministic_fallback"
