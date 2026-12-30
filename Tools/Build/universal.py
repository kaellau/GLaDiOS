#!/usr/bin/env python3
"""Make an ownership-neutral, re-signable archive from a verified GLaDiOS daily build.

Only works on a separate staging copy. No installation, profile creation, account
login, key export, network request or modification of the source build.
"""
from pathlib import Path
import argparse,json,os,plistlib,shutil,struct,subprocess,sys,tempfile,zipfile
import app_version
from compact import from_build

ROOT=Path(__file__).resolve().parents[2]
NOTICES=ROOT/'THIRD-PARTY-NOTICES.md'
BUNDLE_LICENSES=ROOT/'legal/bundle'
SKILL=ROOT/'Tools/Deploy/gladios-deploy'
sys.path.insert(0,str(SKILL/'scripts'))
from deploy import BASE,EXTENSIONS,KIT,LEGACY_KIT,MEMORY,PERSONAL_REQUEST,TUNNEL,call,digest,inspect_universal,read,rename,require,save,sign,signed
SKILL_FILES=('SKILL.md','Windows.html','agents/openai.yaml','references/windows.md','references/jit.md',
             'scripts/deploy.py','scripts/device_check.py','scripts/windows_sign.py','scripts/xcode_profiles.py',
             'scripts/jit_check.py')

def windows_assistant(archive,checksum,out):
    """Pin this exact release in a standalone offline guide, outside the IPA."""
    info,_,minimum=inspect_universal(archive,checksum)
    version=info['MinimumOSVersion']
    revision=info['CFBundleVersion']
    require(revision.isascii() and revision.isdecimal(),'Unexpected GLaDiOS base version')
    data=dict(build=revision+'-local-'+info['IDeckBuild'],sha256=checksum,appOS=version,
              memoryRequested=info.get('IDeckSigningRequest')==PERSONAL_REQUEST,
              helpersOS='.'.join(map(str,minimum)).removesuffix('.0'))
    tag=app_version.release_tag(info)
    if tag:
        data['version']=tag
    template=(SKILL/'Windows.html').read_text(encoding='utf-8')
    marker='const release = null;'
    require(template.count(marker)==1,'Windows assistant template changed')
    with out.open('x',encoding='utf-8') as f:
        f.write(template.replace(marker,'const release = '+json.dumps(data)+';'))

def windows_kit(archive,checksum,guide,out):
    """One download, one unchanged IPA. Include real skill files for Windows without symlinks."""
    require(digest(archive)==checksum and checksum in guide.read_text(encoding='utf-8'),
            'Windows assistant and IPA must be from the same build')
    agent=f"""# GLaDiOS Windows Deployment

Extract the entire archive before continuing. For manual installation, open `1-Start-Here.Windows.html`
in Microsoft Edge (includes built-in English / 中文 toggle) and select `GLaDiOS.ipa`.

Coding Agents should first read [.agents/skills/gladios-deploy/SKILL.md](.agents/skills/gladios-deploy/SKILL.md)
and [Windows Deployment Guide](.agents/skills/gladios-deploy/references/windows.md), and execute commands from the skill directory.
Only use this package from a trusted, verified release. The universal IPA SHA-256 is `{checksum}`.

For local JIT, pairing, or VPN troubleshooting only, go straight to [Local JIT Guide](.agents/skills/gladios-deploy/references/jit.md)
and preserve the existing installation.
For installation or updates, prefer `scripts/deploy.py auto`. Request and preserve the Increased Memory Limit
entitlement on first signing (including Personal Apple IDs), verify `runtime.memoryLimit=true` after launch,
and never downgrade entitlements without explicit user confirmation. Use `auto --repair-memory` to repair memory rights only.
Preserve existing installs, saves, settings, and pairing. Apple login, 2FA, private keys, and pairing credentials remain strictly with the user.
"""
    skill_root='.agents/skills/'+SKILL.name+'/'
    with zipfile.ZipFile(archive) as source:
        files={name:(SKILL/name).read_bytes() for name in SKILL_FILES}
        for name,body in files.items():
            require(body==source.read(KIT+'/'+SKILL.name+'/'+name),'Deployment skill version mismatch')
    with zipfile.ZipFile(out,'x',compression=zipfile.ZIP_DEFLATED) as z:
        z.write(guide,'1-Start-Here.Windows.html')
        z.write(archive,'GLaDiOS.ipa',compress_type=zipfile.ZIP_STORED)
        z.writestr('AGENTS.md',agent)
        for name,body in files.items():
            z.writestr(skill_root+name,body)
    with zipfile.ZipFile(out) as z:
        require(z.testzip() is None,'Windows kit verification failed')

def executable(bundle):
    return bundle/read(bundle/'Info.plist')['CFBundleExecutable']

def debug_strings(data):
    # Limit path normalization strictly to diagnostic text sections in our
    # own linked arm64 executable. No instructions, symbol names or offsets.
    require(struct.unpack_from('<II',data)==(0xfeedfacf,0x0100000c),'Expected an arm64 build')
    pos=32
    for _ in range(struct.unpack_from('<I',data,16)[0]):
        kind,length=struct.unpack_from('<II',data,pos)
        if kind==25:
            for i in range(struct.unpack_from('<I',data,pos+64)[0]):
                section,segment,_,size,offset=struct.unpack_from('<16s16sQQI',data,pos+72+i*80)
                if (segment.rstrip(b'\x00'),section.rstrip(b'\x00')) in {
                    (b'__TEXT',b'__cstring'),(b'__DATA',b'__data'),(b'__TEXT',b'__const')
                }:
                    require(offset and offset+size<=len(data),'Invalid text section')
                    yield offset,offset+size
        pos+=length

def trim_our_build(binary,workspace):
    # Strip the local object paths left by ld. Compiler flags handle new
    # sources. Older static libraries can contain __FILE__ assertion paths
    # and length-prefixed Rust source paths. Retain the exact byte lengths.
    out=binary.with_name(binary.name+'.stripped')
    call('xcrun','strip','-S','-o',out,binary)
    old=out.read_bytes()
    root=workspace.resolve()
    prefix=os.fsencode(str(root)+'/')
    require(len(prefix)>15 and root!=Path.home().resolve(),'Expected a project build directory')
    buf=bytearray(old)
    sections=tuple(debug_strings(old))

    def trim(path):
        clean=b'/build/ideck/'.ljust(len(path)-1,b'_')+b'/'
        for a,b in sections:
            start=buf.find(path,a,b)
            while start>=0:
                end=start+len(path)
                # Keep the existing handling of unframed library paths. For
                # new Xcode aliases only accept a literal, never a suffix of
                # e.g. /Volumes/backup/tmp/... . Ambiguous matches fail below.
                if path==prefix or start==a or buf[start-1]==0:
                    buf[start:end]=clean
                start=buf.find(path,end,b)
        require(len(old)==len(buf) and path not in buf,'Non-text path or length change')

    # Xcode can shorten these system links. Finish checking the full path
    # first because the short spelling is also its suffix.
    trim(prefix)
    for alias in (Path('/var'),Path('/tmp')):
        target=Path('/private')/alias.name
        if root.is_relative_to(target) and alias.is_dir() and alias.resolve()==target:
            short=os.fsencode(str(alias/root.relative_to(target))+'/')
            if short in buf:
                require(len(short)>15,'Expected a project build directory')
                trim(short)
    if buf!=old:out.write_bytes(buf)
    out.chmod(0o755)
    out.replace(binary)

def prepare(src,stage,workspace):
    call('codesign','--verify','--deep','--strict',src)
    payload=stage/'Payload'
    payload.mkdir()
    app=payload/'Madeira.app'
    require(not any(p.is_symlink() for p in src.rglob('*')),'Symlinks are not expected in this build')
    shutil.copytree(src,app)
    info=read(app/'Info.plist')
    old=info['CFBundleIdentifier']
    require(old!=BASE and info.get('IDeckManagedJIT') and ' daily ' in info.get('ChineseEdition',''),
            'Start from a native production build, never a test runner')
    require({p.name for p in (app/'PlugIns').glob('*.appex')}==set(EXTENSIONS),'Unexpected extension list')
    team=signed(app)['com.apple.developer.team-identifier']
    provider=app/'PlugIns'/TUNNEL
    for path,suffix in [(app,'')]+[(app/'PlugIns'/f,v) for f,v in EXTENSIONS.items()]:
        (path/'embedded.mobileprovision').unlink()
        d=rename(read(path/'Info.plist'),old+suffix,BASE+suffix)
        if path==app:
            d.update(IDeckManagedJIT=False,IDeckJITDiagnostics=False,IDeckAutoJITDefault=True)
        save(path/'Info.plist',d)
    fw=app/'Frameworks/BCDChinese.framework'
    require(b'BCD_LOCAL_BENCH' not in executable(fw).read_bytes(),'QA hooks are not allowed')
    data=read(fw/'Info.plist')
    save(fw/'Info.plist',rename(data,old+'.ChineseInterface',BASE+'.ChineseInterface'))
    for bundle in (app,provider):trim_our_build(executable(bundle),workspace)
    kit=stage/KIT
    (kit/'Optional').mkdir(parents=True)
    provider=provider.rename(kit/'Optional'/TUNNEL)
    return finish(stage,app,provider,kit,workspace,[old,team])

def check_requests(app,provider):
    call('codesign','--verify','--deep','--strict',app)
    call('codesign','--verify','--deep','--strict',provider)
    require(read(app/'Info.plist').get('IDeckSigningRequest')==PERSONAL_REQUEST,'Missing signing request')
    require(signed(app)=={'get-task-allow':True,MEMORY[0]:True},'Unexpected host capabilities')
    require(not call('codesign','-d','--entitlements',':-',provider).strip(),'Unexpected tunnel capabilities')
    for name in set(EXTENSIONS)-{TUNNEL}:
        require(signed(app/'PlugIns'/name)=={'get-task-allow':True},'Unexpected helper capabilities')

def inherited_runner_paths(template,member,data):
    """Re-signing can change a signature without changing public compiler paths."""
    if template is None or member not in template.NameToInfo:
        return False
    original=template.read(member)
    pos=data.find(b'/Users/runner')
    while pos>=0:
        end=data.find(b'\0',pos)
        if end<0 or original[pos:end+1]!=data[pos:end+1]:
            return False
        pos=data.find(b'/Users/runner',end+1)
    return True

def finish(stage,app,provider,kit,workspace,private_ids,*,template=None):
    """Request only Personal Team features. Final device signing rebuilds all grants from profiles."""
    # The iv template predates the GLaDiOS driver patches, clean-room rewrites and optional tunnel credits.
    shutil.copyfile(NOTICES,app/'legal'/NOTICES.name)
    licenses_dir=app/'licenses'
    licenses_dir.mkdir(exist_ok=True)
    for name in ('THIRD-PARTY-NOTICES.txt','LICENSE-MADEIRA-EXCEPTION.txt'):
        src_notice=BUNDLE_LICENSES/name
        if src_notice.is_file():
            shutil.copyfile(src_notice,licenses_dir/name)
    info=read(app/'Info.plist')
    save(app/'Info.plist',{**info,'IDeckSigningRequest':PERSONAL_REQUEST})
    for pattern in ('*.dylib','*.framework','*.appex'):
        for obj in sorted(app.rglob(pattern),key=lambda x:len(x.parts),reverse=True):
            sign(obj,'-',{'get-task-allow':True} if obj.suffix=='.appex' else None)
    sign(provider,'-')
    sign(app,'-',{'get-task-allow':True,MEMORY[0]:True})
    check_requests(app,provider)
    for f in SKILL_FILES:
        target=kit/SKILL.name/f
        target.parent.mkdir(exist_ok=True,parents=True)
        shutil.copyfile(SKILL/f,target)
    require('TODO' not in (kit/SKILL.name/'SKILL.md').read_text(),'Deployment skill is incomplete')
    forbidden=[*private_ids,str(Path.home()),str(workspace.resolve())]
    needles=[v.encode(encoding)for v in forbidden for encoding in ('utf-8','utf-16le','utf-16be')]
    for obj in stage.rglob('*'):
        if not obj.is_file():continue
        data=obj.read_bytes()
        if obj==app/'cacert.pem':
            # Preserve the public CA roots used for HTTPS validation.
            require(data.count(b'BEGIN CERTIFICATE')>10 and b'PRIVATE KEY' not in data,'Check the public CA bundle')
        else:
            require(obj.suffix not in ('.mobileprovision','.p12','.cer','.pem','.key','.pyc') and obj.name!='.DS_Store',
                    'Unexpected private artifact')
        member=obj.relative_to(stage).as_posix()
        for v in needles:
            if v in data:
                # The stock LLVM, .NET and StikJIT builds also use GitHub's
                # runner home. Match only strings from the same pinned file.
                require(v==b'/Users/runner' and inherited_runner_paths(template,member,data),
                        'Local identifiers in '+member)
    return app,provider,kit

def build(src,dest,workspace,fast=False,assistant=False,kit_zip=False):
    require(not dest.exists() and not dest.is_symlink() and dest.suffix=='.ipa','Choose a fresh .ipa destination')
    guide=dest.with_suffix('.Windows.html')
    download=dest.with_suffix('.Windows.zip')
    if kit_zip:
        require(not download.exists() and not download.is_symlink(),'Choose a fresh Windows kit destination')
    if assistant:
        require(not guide.exists() and not guide.is_symlink(),'Choose a fresh Windows assistant destination')
    require(not dest.resolve().is_relative_to(src),'Choose a location outside the source app')
    dest.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as work:
        stage=Path(work)/'input'
        stage.mkdir()
        app,provider,kit=prepare(src,stage,workspace)
        archive_stage(stage,app,provider,kit,dest,fast,assistant,kit_zip)

def archive_stage(stage,app,provider,kit,dest,fast=False,assistant=False,kit_zip=False):
    """Seal Payload first for the offline Windows assistant. Never replace output files."""
    guide=dest.with_suffix('.Windows.html')
    download=dest.with_suffix('.Windows.zip')
    archive=stage.parent/'clean.ipa'
    if fast:
        subprocess.run(['/usr/bin/zip','-qry1',archive,'Payload'],cwd=stage,check=True)
    else:from_build(stage,archive)
    with zipfile.ZipFile(archive,'a',compression=zipfile.ZIP_DEFLATED,compresslevel=9)as z:
        for path in sorted(kit.rglob('*')):
            if path.is_file():z.write(path,str(path.relative_to(stage)))
    with zipfile.ZipFile(archive)as z:
        require(z.testzip() is None,'ZIP verification failed')
        require(z.read((app.relative_to(stage)/'legal'/NOTICES.name).as_posix())==NOTICES.read_bytes(),
                'Bundled third-party notices differ from the release source')
        require(not any(x.endswith('embedded.mobileprovision')for x in z.namelist()),'Profile in archive')
        require(set(p.filename for p in z.infolist() if not p.is_dir())==
                {str(p.relative_to(stage)) for p in stage.rglob('*')if p.is_file()},'File inventory changed')
    unpacked=stage.parent/'verify'
    call('ditto','-x','-k',archive,unpacked)
    check_requests(unpacked/app.relative_to(stage),unpacked/provider.relative_to(stage))
    checksum=digest(archive)
    if assistant or kit_zip:
        windows_assistant(archive,checksum,stage.parent/'Windows.html')
    if kit_zip:
        windows_kit(archive,checksum,stage.parent/'Windows.html',stage.parent/'Windows.zip')
    os.link(archive,dest)
    if assistant:
        os.link(stage.parent/'Windows.html',guide)
    if kit_zip:
        os.link(stage.parent/'Windows.zip',download)
    print('Re-signable GLaDiOS',dest.name,dest.stat().st_size,'bytes. SHA256',checksum)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('source',type=Path)
    p.add_argument('destination',type=Path)
    p.add_argument('--workspace',type=Path,default=ROOT.parent)
    p.add_argument('--fast',action='store_true',help='Use quick ZIP compression for a local preflight')
    p.add_argument('--windows-assistant',action='store_true',help='Also write a local Windows.html pinned to this IPA')
    p.add_argument('--windows-kit',action='store_true',help='Bundle the same IPA, offline assistant and agent skill in one ZIP')
    a=p.parse_args()
    os.umask(0o077)
    build(a.source.resolve(strict=True),a.destination.absolute(),a.workspace,a.fast,a.windows_assistant,a.windows_kit)
