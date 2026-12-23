"""HTTP shell: static files, SPA pages and unchanged timing middleware."""
import os
import json
import time
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from app.core.config import BASE


class ApplicationHTTP:
    def __init__(self, *, base=BASE):
        self.app = FastAPI(title='ИИ-Аналитик звонков')
        self.app.mount('/static',StaticFiles(directory=base/'app/static'),name='static')
        self.templates = Jinja2Templates(directory=base/'app/templates')
        self.app.middleware('http')(self.request_timing)
        self.app.add_api_route('/',self.index,methods=['GET'],response_class=HTMLResponse)
        self.app.add_api_route('/app/{path:path}',self.app_route,methods=['GET'],response_class=HTMLResponse)

    async def request_timing(self,request:Request,call_next):
        """Expose request duration and log slow API responses without query data."""
        started=time.perf_counter(); response=None
        try:
            response=await call_next(request)
            return response
        finally:
            elapsed_ms=round((time.perf_counter()-started)*1000,1)
            if response is not None:
                response.headers['Server-Timing']=f'app;dur={elapsed_ms:.1f}'
                response.headers['X-Response-Time-Ms']=f'{elapsed_ms:.1f}'
            slow_ms=max(100,int(os.getenv('SLOW_API_MS','500')))
            if request.url.path.startswith('/api/') and elapsed_ms>=slow_ms:
                print(json.dumps({'event':'slow_api','method':request.method,'path':request.url.path,
                                  'status':getattr(response,'status_code',500),'duration_ms':elapsed_ms},
                                 ensure_ascii=False,separators=(',',':')))

    def index(self,request:Request): return self.templates.TemplateResponse('index.html',{'request':request})

    def app_route(self,path:str,request:Request): return self.templates.TemplateResponse('index.html',{'request':request})

