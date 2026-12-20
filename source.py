from pathlib import Path
import zipfile
with zipfile.ZipFile('Kumo-2.3.8-source.zip','w',zipfile.ZIP_DEFLATED) as z:
    for pattern in ['*.cs','updates/*.cs','updates/notes.txt','updates/sign.py','build/patch.sh','build/sign238.sh','build/check222.sh','build/wine238.sh','build/gui238.py','build/wine-env','build/make221.sh','build/ref.sh','pkg/targets.json','pkg/*.py','pkg/*.sha256','pkg/使用说明.txt','pkg/llama/LICENSE.txt','pkg/py/python312._pth',
                    '*.ico','*.nsi','mpc-hc64.ini','manifest.py','README.md','BUILDING.md','CHANGELOG.md','docs/Kumo-2.3.8-English.png','.gitignore','.gitattributes','COPYING.txt','tests/*.py','tests/*.json','tests/*.cs','tests/翻译回归.md','tests/Recheck.cmd',
                    'test_context.py','requirements.txt','component-sha256.txt','build/compile.sh','build/bootstrap.py',
                    'make.sh','source.py','model_pack.py','licenses/*','Kumo-2.3.8-Tests.txt']:
        for p in sorted(Path('.').glob(pattern)):z.write(p)
