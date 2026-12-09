import pytest

from hybrid_agent.env import Observation

from hybrid_agent.mcp_service.runner import apply_expected_files
from hybrid_agent.pipeline import implicit_download_completion
from hybrid_agent.task_specs import requests_file_upload
from hybrid_agent.verifiers import CompletionVerifier


@pytest.mark.parametrize(('instruction', 'upload'), [
    ('从网页下载视频，再上传到另一个云空间', True),
    ('下载 https://files.example/v.mp4，然后把它传到网盘', True),
    ('Download a video and UPLOAD it to Drive', True),
    ('Download an uploaded video', False),
    ('Download the video without uploading it anywhere', False),
    ('下载我上传的视频，不要再次上传', False),
    ('下载已经上传到云盘的视频', False),
    ('下载 https://files.example/upload/video.mp4', False),
    ('Search for the upload page', False),
    ('查找上传按钮', False),
])
def test_upload_intent(instruction, upload):
    assert requests_file_upload(instruction) is upload


def test_download_cannot_finish_cloud_transfer(tmp_path):
    video = tmp_path / 'movie.mp4'
    video.write_bytes(b'downloaded bytes')
    task = '下载视频并上传至网盘'
    facts = [{'path': str(video), 'completed': True}]
    assert implicit_download_completion({'status': 'unknown'}, facts, task) is None

    completion = CompletionVerifier(task)
    assert completion.upload_review_id in {c['id'] for c in completion.public_spec['checks']}
    completion.observe(None, {'action': 'upload_file', 'file_selected': True, 'status': 'executed'})
    assert completion.evaluate()['status'] == 'unknown'


def test_file_only_contract_still_requires_destination_after_download():
    task = 'Download the source and upload it to the drive'
    verifier = CompletionVerifier(task, {'checks': [
        {'kind': 'download', 'url': 'https://source.example/clip.mp4'}]})
    assert verifier.upload_review_id
    # Even a confirmed environment verdict cannot override the missing local file.
    report = verifier.evaluate(upload_verified_by_environment=True)
    assert report['status'] != 'passed'
    assert next(c for c in report['checks'] if c['id'] == verifier.upload_review_id)['status'] == 'passed'


def test_ordinary_page_text_is_not_an_upload_receipt():
    verifier = CompletionVerifier('下载视频并上传到云盘', {'checks': [
        {'kind': 'text_present', 'url': 'https://cloud.example/', 'text': '欢迎'}
    ]})
    verifier.observe(Observation(context=[{'kind': 'browser_ax', 'url': 'https://cloud.example/',
                                           'nodes': [{'name': '欢迎'}]}]))
    assert verifier.evaluate()['status'] == 'unknown'


def test_upload_requires_selection_and_fresh_destination_evidence():
    task = 'Download the source and upload it to the drive'
    url = 'https://cloud.example/folder'
    verifier = CompletionVerifier(task, {'checks': [
        {'kind': 'upload_confirmed', 'url': url, 'filename': 'movie.mp4',
         'text': 'movie.mp4 uploaded successfully'}]})
    selected = {'action': 'upload_file', 'status': 'executed', 'dispatched': True, 'file_selected': True,
                'filename': 'movie.mp4', 'artifact_id': 'movie', 'page_url': url}

    def observe_page(current_url, message, info=None):
        verifier.observe(Observation(context=[{'kind': 'browser_ax', 'url': current_url,
                                               'nodes': [{'name': message}]}]), info)
        return verifier.evaluate()['status']

    confirmed = 'movie.mp4 uploaded successfully'
    # A success string in the first screen ever observed is not a fresh upload.
    assert observe_page(url, confirmed, selected) != 'passed'
    # A visible filename or banner that existed before selection is insufficient.
    assert observe_page(url, confirmed) != 'passed'
    assert observe_page(url, confirmed, {**selected, 'filename': 'wrong.mp4'}) != 'passed'
    assert observe_page(url, confirmed, {**selected, 'page_url': 'https://other.example'}) != 'passed'
    assert observe_page(url, confirmed, selected) != 'passed'
    assert observe_page(url, 'movie.mp4 uploading') != 'passed'
    assert observe_page('https://source.example/', confirmed) != 'passed'
    assert observe_page(url, confirmed) == 'passed'


def test_mcp_file_check_preserves_destination_verdict(tmp_path):
    video = tmp_path / 'movie.mp4'
    video.write_bytes(b'video')
    pending_verdict = {'success': False, 'termination_reason': 'completion_inconclusive',
                       'verification': {'status': 'unknown'}}
    result = apply_expected_files(pending_verdict.copy(), [str(video)], upload_required=True)
    assert result['resolved_files'] == [str(video)]
    assert result['success'] is False and result['verification']['status'] == 'unknown'

    verified = {'success': True, 'termination_reason': 'verified_by_model',
                'verification': {'status': 'passed', 'source': 'independent_model_review'}}
    assert apply_expected_files(verified.copy(), [str(video)], upload_required=True)['verification'] == verified['verification']
    video.unlink()
    missing = apply_expected_files(verified.copy(), [str(video)], upload_required=True)
    assert missing['success'] is False and missing['termination_reason'] == 'artifact_missing'


def test_semantic_upload_verdict_requires_observation_and_survives_final_evaluation(monkeypatch):
    from types import SimpleNamespace
    from hybrid_agent.pipeline import Pipeline
    from hybrid_agent.pipeline_types import AgentResult, StepState

    task = '下载后将视频上传至云盘'
    pipeline = object.__new__(Pipeline)
    pipeline.run_id = 'upload-review'
    pipeline.completion = CompletionVerifier(task)
    pipeline.expected_files = []
    pipeline.env = SimpleNamespace(evaluation_available=False)
    pipeline._model_final_report = None
    pipeline._phase_timings = []
    pipeline._selected_uploads = {}
    state = StepState(task=task)
    assert not pipeline._verify_finish(state, '')[0]

    state.obs = Observation(context=[{'kind': 'browser_ax', 'url': 'https://cloud.example/',
                                      'nodes': [{'name': 'movie.mp4 上传完成'}]}])
    pipeline.completion.observe(state.obs)
    monkeypatch.setattr(pipeline, '_publish_review', lambda *_: None)
    monkeypatch.setattr(pipeline, '_final_code_evidence', lambda *_: {})
    monkeypatch.setattr(pipeline, '_finish_evidence_fingerprint', lambda *_: 'same')
    monkeypatch.setattr(pipeline, '_emit', lambda *args, **kw: None)
    def review(state, step, execution, code, identity):
        assert '文件选择' in step['expected_evidence']
        assert any('上传完成' in req for req in step['unresolved_requirements'])
        return {'method': 'model', 'status': 'passed', 'reason': '目标目录显示 movie.mp4 上传完成',
                'evidence': ['movie.mp4 上传完成']}
    monkeypatch.setattr(pipeline, '_review_visual', review)
    assert pipeline._verify_finish(state, '')[0]
    monkeypatch.setattr(pipeline, '_parallel_final_snapshot',
                        lambda: (pipeline.completion.evaluate(), [], state.obs))
    result = AgentResult(task=task)
    pipeline._evaluate(result)
    assert result.success and result.termination_reason == 'verified_by_model'


def test_explicit_confirmation_can_be_a_new_receipt_page_in_the_same_tab():
    start = 'https://cloud.example/upload'
    receipt = 'https://cloud.example/receipt'
    verifier = CompletionVerifier('Upload the video', {'checks': [{
        'kind': 'upload_confirmed', 'url': receipt, 'filename': 'movie.mp4', 'text': 'movie.mp4 accepted'
    }]})
    verifier.observe({'kind': 'browser_ax', 'page_id': 'dest', 'url': start, 'nodes': []})
    selection = {'action': 'upload_file', 'status': 'executed', 'dispatched': True, 'file_selected': True,
                 'filename': 'movie.mp4', 'artifact_id': 'movie', 'page_url': start, 'page_id': 'dest'}
    page = {'kind': 'browser_ax', 'url': receipt, 'nodes': [{'name': 'movie.mp4 accepted'}]}
    verifier.observe(dict(page, page_id='unrelated'), selection)
    assert verifier.evaluate()['status'] != 'passed'
    verifier.observe(dict(page, page_id='dest'))
    assert verifier.evaluate()['status'] == 'passed'


def test_iframe_warning_does_not_hide_fresh_main_frame_receipt():
    url = 'https://cloud.example/folder'
    text = 'movie.mp4 uploaded'
    verifier = CompletionVerifier('Upload the video', {'checks': [{
        'kind': 'upload_confirmed', 'url': url, 'filename': 'movie.mp4', 'text': text
    }]})
    page = {'kind': 'browser_ax', 'url': url, 'frame_id': 'main', 'warnings': ['iframe content may be incomplete'],
            'main_frame_ax_complete': False, 'nodes': []}
    selection = {'action': 'upload_file', 'status': 'executed', 'dispatched': True, 'file_selected': True,
                 'filename': 'movie.mp4', 'artifact_id': 'clip', 'page_url': url}
    verifier.observe(page, selection)
    # A truncated main frame cannot prove that the earlier receipt was absent.
    main_receipt = {'name': text, 'frame_id': 'main'}
    verifier.observe(dict(page, nodes=[main_receipt], main_frame_ax_complete=True))
    assert verifier.evaluate()['status'] != 'passed'
    # A matching string in a child frame is insufficient for this top-level URL.
    verifier.observe(dict(page, nodes=[{'name': text, 'frame_id': 'child'}], main_frame_ax_complete=True))
    assert verifier.evaluate()['status'] != 'passed'
    verifier.observe(dict(page, nodes=[main_receipt], main_frame_ax_complete=True))
    assert verifier.evaluate()['status'] == 'passed'
