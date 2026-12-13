import time
from .common import ROOT, SYSTEM_RULES, load_kb, call_llm

def answer(question):
    kb = load_kb()
    full_text = "\\n\\n".join(x["raw"] for x in kb)
    system = SYSTEM_RULES + "\\n\\nKNOWLEDGE BASE:\\n" + full_text
    start = time.perf_counter()
    text, tok_in, tok_out, provider_latency = call_llm(system, question)
    return {"question": question, "answer": text, "input_tokens": tok_in,
            "output_tokens": tok_out, "latency_s": round(time.perf_counter()-start, 3),
            "provider_latency_s": provider_latency, "llm_called": True}
