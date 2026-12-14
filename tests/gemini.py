import sys, json, importlib.util
from pathlib import Path
from unittest.mock import patch
file = Path(sys.argv[1] if len(sys.argv)>1 else 'mods/fleet/collect.py')
spec=importlib.util.spec_from_file_location('collect',file)
c=importlib.util.module_from_spec(spec);spec.loader.exec_module(c)
with patch.object(c.subprocess,'run') as run:
    c.limits(get=lambda _: {'connections':[]});run.assert_not_called()
    run.return_value.stdout=json.dumps({'response':'Gemini Models\tWeekly Limit Remaining\t98%\t2030-12-01T00:00:00Z\nGemini Models\tFive Hour Limit Remaining\t93%\t2030-11-30T10:00:00Z\nOther\tWeekly Limit Remaining\t1%\t'})
    q=c.gemini_limits()['quotas'];assert [(x['label'],x['used']) for x in q]==[('5h',7),('Weekly',2)]
    assert run.call_args.args[0][1:]==['usage','--json']
    run.return_value.stdout='{}';assert c.gemini_limits()['error']
    run.side_effect=OSError('private');assert 'private' not in str(c.gemini_limits())
print('Gemini collector checks passed')
