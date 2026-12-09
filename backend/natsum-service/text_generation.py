"""The simple text port delegates to the same single-call model owner."""
from pathlib import Path
from omlx import ModelError
from workspace_model import generate_workspace_text


def generate_text(server,bridge,params):
    if not isinstance(params,dict) or not isinstance(params.get('prompt'),str):
        raise ModelError(400,'invalid_text_request','需要文本生成内容')
    if not params['prompt'] or len(params['prompt'].encode('utf-8'))>4*1024*1024:
        raise ModelError(400,'invalid_text_request','文本生成内容为空或超过请求容量')
    if params.get('workspacePath') is not None:
        if not isinstance(params['workspacePath'],str) or str(Path(params['workspacePath']).resolve())!=server.workspace.root:
            raise ModelError(403,'workspace_mismatch','生成请求不属于当前项目')
    # Rich message/tool input is validated against the original Agent schema.
    return generate_workspace_text(server,bridge,{key:params[key] for key in
        ('selection','prompt','requestId','querySource','maxOutputTokens') if key in params})
