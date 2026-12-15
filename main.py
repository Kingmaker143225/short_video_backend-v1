import json, subprocess, tempfile, shutil, uuid
from pathlib import Path
from fastapi import FastAPI, Request, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask
app=FastAPI()
app.add_middleware(CORSMiddleware,allow_origins=['http://localhost:5173','http://127.0.0.1:5173', 'https://short-video-frontend-v1.vercel.app/'],allow_methods=['*'],allow_headers=['*'])
def run(args):
    p=subprocess.run(['ffmpeg','-hide_banner','-loglevel','error','-y',*map(str,args)],capture_output=True,text=True)
    if p.returncode: raise RuntimeError(p.stderr[-2000:])
@app.get('/health')
def health(): return {'ffmpeg':bool(shutil.which('ffmpeg'))}
@app.post('/render')
async def render(request: Request):
    import asyncio
    form=await request.form(max_files=250,max_fields=250)
    root=Path(tempfile.mkdtemp(prefix='motion-'))
    try:
        cfg=json.loads(form['config']); scenes=cfg['scenes']; fps=int(cfg['fps']); w,h=map(int,cfg['size'].split('x'))
        if not 1<=len(scenes)<=100 or fps not in (24,30,60) or (w,h) not in [(720,1280),(1080,1920),(2160,3840),(1280,720),(1920,1080),(3840,2160),(1080,1080)]: raise ValueError('Invalid settings')
        async def save(key):
            f=form.get(key)
            if not f or not hasattr(f,'read'): return None
            p=root/key
            with p.open('wb') as out:
                while chunk:=await f.read(1024*1024): out.write(chunk)
            return p
        images=[]; voices=[]
        for i,s in enumerate(scenes):
            images.append(await save(f'image{i}')); voices.append(await save(f'voice{i}'))
            if not images[-1]: raise ValueError(f'Missing image for scene {i+1}')
        narration=await save('narration'); music=await save('music')
        def work():
            clips=[]; total=0
            for i,s in enumerate(scenes):
                d=float(s['duration']); effect=s['effect']; n=round(d*fps)
                if not 0.5<=d<=120: raise ValueError('Scene duration must be 0.5–120 seconds')
                total+=n/fps
                z={'zoom':'1+0.15*on/'+str(n),'out':'1.15-0.15*on/'+str(n),'left':'1.15','right':'1.15','fly':'1.12','static':'1','shake':'1.08','divine':'1.03'}.get(effect,'1')
                x={'left':f'(iw-iw/zoom)*(1-on/{n})','right':f'(iw-iw/zoom)*on/{n}','fly':f'(iw-iw/zoom)*on/{n}','shake':'(iw-iw/zoom)*(0.5+0.4*sin(on*0.8))'}.get(effect,'(iw-iw/zoom)/2')
                vf=f"scale={w*2}:{h*2}:force_original_aspect_ratio=increase,crop={w*2}:{h*2},zoompan=z='{z}':x='{x}':y='(ih-ih/zoom)/2':d={n}:s={w}x{h}:fps={fps},setsar=1"
                if effect=='divine': vf+=',eq=brightness=0.06:saturation=1.2'
                if s.get('fade'): vf+=f',fade=t=in:st=0:d={min(.35,d/3)},fade=t=out:st={max(0,d-.35)}:d={min(.35,d/3)}'
                p=root/f'clip{i}.mp4'; args=['-i',images[i]]
                args+=['-i',voices[i]] if voices[i] else ['-f','lavfi','-i','anullsrc=r=48000:cl=stereo']
                run(args+['-map','0:v:0','-map','1:a:0','-vf',vf,'-af','apad','-t',str(n/fps),'-c:v','libx264','-threads','2','-preset','veryfast','-pix_fmt','yuv420p','-c:a','aac','-ar','48000','-ac','2',p]); clips.append(p)
            listing=root/'list.txt'; listing.write_text('\n'.join(f"file '{p.as_posix()}'" for p in clips)); joined=root/'joined.mp4'; run(['-f','concat','-safe','0','-i',listing,'-c','copy',joined]); out=root/'video.mp4'
            args=['-i',joined]; filters=['[0:a]volume=1[a0]']; labels=['[a0]']; j=1
            for file,vol in [(narration,1),(music,max(0,min(1,float(cfg.get('musicVolume',.15)))) )]:
                if file:
                    args+=['-i',file]; filters.append(f'[{j}:a]aresample=48000,volume={vol},apad[a{j}]'); labels.append(f'[a{j}]'); j+=1
            if j>1: run(args+['-filter_complex',';'.join(filters)+ ';'+''.join(labels)+f'amix=inputs={j}:duration=first:normalize=0,alimiter=limit=0.95[a]','-map','0:v','-map','[a]','-c:v','copy','-c:a','aac','-t',total,'-movflags','+faststart',out])
            else: run(['-i',joined,'-c','copy','-movflags','+faststart',out])
            return out
        out=await asyncio.to_thread(work)
        return FileResponse(out,media_type='video/mp4',filename='motion-video.mp4',background=BackgroundTask(shutil.rmtree,root,ignore_errors=True))
    except Exception as e:
        shutil.rmtree(root,ignore_errors=True); raise HTTPException(400,str(e))
