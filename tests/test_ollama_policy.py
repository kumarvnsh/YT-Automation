import json
from unittest import mock

from src import ollama_policy
from src.ollama_policy import bounded_request,server_environment,compact_local_prompt


class _Tags:
    def __init__(self,names):self.body=json.dumps({'models':[{'name':n} for n in names]}).encode()
    def __enter__(self):return self
    def __exit__(self,*a):return False
    def read(self):return self.body


def _writer(names,env=None,cfg=None):
    with mock.patch.dict('os.environ',env or {},clear=True), \
         mock.patch.object(ollama_policy.urllib.request,'urlopen',return_value=_Tags(names)):
        return ollama_policy.writer_model('http://x',cfg or {})


class _Cfg(dict):
    def get(self,key,default=None):return super().get(key,default)


def test_writer_model_uses_the_9b_when_pulled_and_falls_back_to_the_chat_model():
    assert _writer(['qwen3:8b','qwen3.5:9b'])=='qwen3.5:9b'
    assert _writer(['gemma4:12b-it-qat'])=='qwen3.5:9b'  # the chat model is the same 9B since 9 Dec
    assert _writer(['qwen3:8b'],{'REVIEW_MODEL':'other:7b'})=='other:7b'
    assert _writer(['qwen3:8b','big:14b'],cfg=_Cfg({'local_ai.writer_model':'big:14b'}))=='big:14b'
    assert _writer(['qwen3:8b','env:1b'],{'WRITER_MODEL':'env:1b'})=='env:1b'


def test_memory_policy_overrides_unbounded_caller_settings_without_mutating_input():
    original={'keep_alive':-1,'options':{'num_ctx':32768,'temperature':.3}}
    actual=bounded_request(original)
    assert actual['keep_alive']=='60s' and actual['options']['num_ctx']==8192
    assert original['keep_alive']==-1 and original['options']['num_ctx']==32768
    assert server_environment({'OLLAMA_NUM_PARALLEL':'4','EXISTING':'preserved'})['OLLAMA_NUM_PARALLEL']=='1'


def test_local_prompt_retains_role_and_assignment_and_discloses_abbreviation():
    prompt='ROLE: analyst\n'+('evidence '*10000)+'\nASSIGNMENT: compare creators'
    result=compact_local_prompt(prompt)
    assert len(result)<=18000
    assert result.startswith('ROLE: analyst') and result.endswith('ASSIGNMENT: compare creators')
    assert 'evidence abbreviated' in result
    assert compact_local_prompt('short')=='short'


def test_local_snapshot_is_valid_json_with_all_platforms_and_explicit_coverage():
    evidence = {
        'age_performance': {'videos': [
            {'id': str(i), 'checkpoints': {'24': {'views': i}, '72': {'views': i + 2}}}
            for i in range(1000)]},
        'facebook_analytics': {'status': 'connected', 'window_views': 15131},
        'instagram_analytics': {'status': 'connected'},
        'pipeline': {'phase': 'watching'},
        'uploads': [{'video_id': 'newest', 'facebook': {'status': 'uploaded'}}],
    }
    original = json.dumps(evidence)
    prompt = 'ROLE: operations\nEVIDENCE SNAPSHOT: '+original+'\nASSIGNMENT: check platforms'
    compact = compact_local_prompt(prompt)
    assert len(compact) <= 18000 and compact.startswith('ROLE: operations')
    raw = compact.split('\nEVIDENCE SNAPSHOT: ', 1)[1]
    sampled, end = json.JSONDecoder().raw_decode(raw)
    assert raw[end:] == '\nASSIGNMENT: check platforms'
    assert sampled['_snapshot_coverage']['mode'] == 'sampled_for_local_context'
    assert 'not source JSON truncation' in sampled['_snapshot_coverage']['note']
    assert set(sampled['data']) == set(evidence)
    assert sampled['data']['facebook_analytics'] == evidence['facebook_analytics']
    rows = sampled['data']['age_performance']['videos']
    assert rows[0] == evidence['age_performance']['videos'][0]
    assert rows[-1] == evidence['age_performance']['videos'][-1]
    assert json.dumps(evidence) == original


def test_local_snapshot_fails_instead_of_cutting_when_sections_cannot_fit():
    import pytest
    prompt = 'role' * 5000 + '\nEVIDENCE SNAPSHOT: {"views":1}\nASSIGNMENT: check'
    with pytest.raises(ValueError, match='cannot fit'):
        compact_local_prompt(prompt)


def test_local_prompt_shortens_old_reports_and_choices_so_evidence_fits():
    # 8 Dec 2026: two earlier reports and the owner's choices left the evidence too little room,
    # so every local run failed with "cannot fit" once Neon High's quota ran out.
    evidence = {'videos': [{'id': str(i), 'title': 't' * 40, 'views': i, 'checkpoints': {'1': i, '6': i, '24': i}}
                           for i in range(400)],
                'schedule': {'hours': list(range(24))}, 'publishing': {'last': 'ok', 'note': 'x' * 300}}
    prompt = ('ROLE: ops\nOWNER NOTES: keep it short\nPREVIOUS RESULTS: ' + json.dumps(['r' * 3000, 's' * 3000])
              + '\nEVIDENCE SNAPSHOT: ' + json.dumps(evidence)
              + '\nASSIGNMENT: check FINDINGS_JSON: {"active_failures":[]}'
              + '\nOWNER STRATEGY CHOICES: ' + json.dumps([{'key': 'k' + str(i), 'q': 'q' * 500} for i in range(12)])[:6000]
              + '\nOPEN PROBLEMS: Currently open failure keys: late-upload (Operator: watching).')
    compact = compact_local_prompt(prompt)
    assert len(compact) <= 18000
    assert compact.startswith('ROLE: ops\nOWNER NOTES: keep it short\nPREVIOUS RESULTS: ["rrr')
    assert 'PREVIOUS RESULTS: ["' + 'r' * 500 in compact and compact.count('[abbreviated for local memory limits]') >= 1
    assert compact.endswith('\nOPEN PROBLEMS: Currently open failure keys: late-upload (Operator: watching).')
    assert 'ASSIGNMENT: check FINDINGS_JSON: {"active_failures":[]}' in compact
    raw = compact.split('\nEVIDENCE SNAPSHOT: ', 1)[1]
    sampled, _ = json.JSONDecoder().raw_decode(raw)
    assert set(sampled['data']) == set(evidence)
