"""Resource limits for the always-on 16 GB automation laptop."""
import json
import os
import urllib.request

# Owner, 9 Dec 2026: two local models only, one loaded at a time (OLLAMA_MAX_LOADED_MODELS=1):
# qwen3.5:9b for chat, tool calls, written analysis and image checks, and Gemma 4 12B for jokes
# (config local_ai.qwen_model_for). qwen3.5:9b is ~40% slower than the old qwen3:8b at 8K context.
# Always call it with think=False: with thinking on it overran 3,000 tokens without answering.
CHAT_MODEL='qwen3.5:9b'
WRITER_MODEL='qwen3.5:9b'

SERVER_SETTINGS={
    'OLLAMA_KEEP_ALIVE':'60s',
    'OLLAMA_MAX_LOADED_MODELS':'1',
    'OLLAMA_NUM_PARALLEL':'1',
    'OLLAMA_CONTEXT_LENGTH':'4096',
    'OLLAMA_MAX_QUEUE':'4',
    # Owner, 9 Dec: an 8-bit context cache needs about half the VRAM of f16 (it needs flash attention), so 8K
    # requests fit on the 8 GB GPU instead of spilling layers to the CPU.
    'OLLAMA_FLASH_ATTENTION':'1',
    'OLLAMA_KV_CACHE_TYPE':'q8_0',
}


def server_environment(environment):
    return {**environment,**SERVER_SETTINGS}


def bounded_request(payload):
    result={**payload,'keep_alive':'60s'}
    options=dict(payload.get('options') or {})
    options['num_ctx']=max(1024,min(8192,int(options.get('num_ctx',4096))))
    result['options']=options
    return result


def chat_model():
    return os.environ.get('REVIEW_MODEL') or CHAT_MODEL


def writer_model(host,cfg=None):
    """The written-analysis model: WRITER_MODEL env, then config local_ai.writer_model, then the default.
    Falls back to the chat model when the writer is not pulled, so a fresh machine still writes reviews."""
    wanted=os.environ.get('WRITER_MODEL')
    if not wanted:
        try:
            if cfg is None:
                from src.config import load_config
                cfg=load_config()
            wanted=cfg.get('local_ai.writer_model')
        except Exception:
            wanted=None
    wanted=wanted or WRITER_MODEL
    try:
        with urllib.request.urlopen(host+'/api/tags',timeout=5) as resp:
            names={m.get('name') for m in json.loads(resp.read()).get('models',[])}
    except (OSError,ValueError):
        return wanted  # let the real request report the server problem
    if wanted in names or (':' not in wanted and wanted+':latest' in names):
        return wanted
    return chat_model()


# Labelled prompt lines that may be shortened (newest content first is kept) so the evidence keeps
# room in the local context. Bot prompts carry two earlier reports (~6K) and the owner's strategy
# choices (~6K); with them whole, the evidence had ~1-2K left while it needs ~5.5K even fully
# sampled, so every local run failed from 8 Dec 2026 when Neon High's quota ran out.
SHRINKABLE_SECTIONS=('\nPREVIOUS RESULTS: ','\nOWNER STRATEGY CHOICES: ')
SECTION_MIN=600
EVIDENCE_FLOOR=8000
SECTION_NOTE=' [abbreviated for local memory limits]'


def _shrink_sections(text,excess):
    """Shorten the labelled sections in `text` until `excess` characters are freed (or each is at its minimum)."""
    for label in SHRINKABLE_SECTIONS:
        if excess<=0:break
        start=text.find(label)
        if start<0:continue
        body_start=start+len(label)
        end=text.find('\n',body_start)
        end=len(text) if end<0 else end
        body=text[body_start:end]
        keep=max(SECTION_MIN,len(body)-excess-len(SECTION_NOTE))
        if keep>=len(body):continue
        text=text[:body_start]+body[:keep]+SECTION_NOTE+text[end:]
        excess-=len(body)-keep-len(SECTION_NOTE)
    return text


def compact_local_prompt(text,limit=18000):
    if len(text)<=limit:return text
    marker='\nEVIDENCE SNAPSHOT: '
    if marker in text:
        from .evidence_prompt import snapshot_json
        prefix, raw = text.split(marker, 1)
        evidence, end = json.JSONDecoder().raw_decode(raw)
        suffix = raw[end:]
        want = min(EVIDENCE_FLOOR, len(json.dumps(evidence, default=str, ensure_ascii=False, separators=(',', ':'))))
        excess = len(prefix)+len(marker)+len(suffix)+want-limit
        if excess > 0:
            prefix = _shrink_sections(prefix, excess)
            excess = len(prefix)+len(marker)+len(suffix)+want-limit
            suffix = _shrink_sections(suffix, excess)
        budget = limit-len(prefix)-len(marker)-len(suffix)
        return prefix+marker+snapshot_json(evidence, budget)+suffix
    # Keep the role/constraints and the final assignment. Explicitly disclose
    # that the middle evidence was abbreviated rather than imply a full review.
    return text[:3000]+'\n[Local evidence abbreviated to fit memory limits; do not infer missing numbers.]\n'+text[-(limit-3100):]
