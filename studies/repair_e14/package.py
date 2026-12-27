"""Small reproducibility pack. SQLite files and unredacted input or probe rows are not bundled."""
import sys, zipfile, hashlib
from pathlib import Path
here=Path(__file__).resolve().parent
repo=here.parents[1]
def sha(path):
    with path.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def release(dest):
    manifest=here/'release.sha256'
    paths=[p for p in sorted(here.rglob('*')) if p.is_file() and p!=manifest
           and '__pycache__' not in p.parts and p.suffix not in ('.tmp','.partial','.part','.zip')]
    if dest.resolve().is_relative_to(here):raise ValueError('Choose an output path outside the study.')
    manifest.write_text(''.join(f'{sha(p)}  {p.relative_to(repo)}\n' for p in paths))
    files=[*paths,manifest]
    older=here.parent/'repair_e12'
    files.append(older/'release.sha256')
    middle=here.parent/'repair_e13'
    files.append(middle/'release.sha256')
    deps=(middle/'release.sha256').read_text().splitlines()+(older/'dependencies.sha256').read_text().splitlines()+(older/'release.sha256').read_text().splitlines()
    for line in deps:
        h,rel=line.split()
        assert sha(repo/rel)==h
        files.append(repo/rel)
    with zipfile.ZipFile(dest,'w',zipfile.ZIP_DEFLATED,compresslevel=6) as z:
        for path in sorted(set(files)):
            member=zipfile.ZipInfo(str(path.relative_to(repo)),(2026,12,27,0,0,0))
            member.external_attr=0o100644<<16
            z.writestr(member,path.read_bytes(),compress_type=zipfile.ZIP_DEFLATED)
    print(sha(dest),dest,len(files))
if __name__=='__main__':release(Path(sys.argv[1]))
