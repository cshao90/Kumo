from pathlib import Path
root=Path('pkg')
lines=[]
for p in sorted(root.rglob('*'),reverse=True):
    if '__pycache__' in p.parts or p.suffix in {'.whl','.pyc'}:continue
    rel=str(p.relative_to(root)).replace('/',chr(92)).replace('$','$$')
    lines.append(('RMDir' if p.is_dir() else 'Delete')+' "$INSTDIR\\'+rel+'"')
Path('remove-files.nsh').write_text('\n'.join(lines),'utf-8-sig')
Path('mpc-hc64.ini').write_text('[Settings]\r\nInterfaceLanguage=2052\r\nUpdaterAutoCheck=0\r\n[Mouse]\r\nButtonLeft=889\r\nButtonLeftDblClick=830\r\n','utf-16')
