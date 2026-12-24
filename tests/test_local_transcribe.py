import os,tempfile,asyncio,unittest
from unittest.mock import patch
from types import SimpleNamespace
os.environ.setdefault('DATABASE_URL','sqlite:////tmp/asr_integration_tests.sqlite3')
from app import main as m
from app.modules.call_analysis import transcription

class FakeClient:
    response=None
    urls=[]
    def __init__(self,**kwargs):pass
    async def __aenter__(self):return self
    async def __aexit__(self,*args):pass
    async def post(self,url,**kwargs):
        self.urls.append(url)
        return self.response

class LocalASRTests(unittest.TestCase):
    def invoke(self,data,status=200):
        FakeClient.urls=[]
        FakeClient.response=SimpleNamespace(status_code=status,json=lambda:data)
        with tempfile.TemporaryDirectory() as directory:
            path=os.path.join(directory, 'audio.mp3')
            with open(path,'wb') as audio: audio.write(b'audio')
            with patch.object(transcription,'getset',return_value='local_whisper'),patch.object(m.httpx,'AsyncClient',FakeClient):
                return asyncio.run(m.transcribe(None,path))

    def test_local_speakers_and_timestamps_are_preserved(self):
        segments=[{'start':1.2,'end':2.8,'speaker':'Спикер 1','text':'Добрый день'}]
        result=self.invoke({'text':'Спикер 1: Добрый день','segments':segments})
        self.assertEqual(result[1],segments)
        self.assertEqual(FakeClient.urls,['http://local-asr:8080/v1/transcribe'])

    def test_local_failure_never_falls_back_to_nexara(self):
        with self.assertRaises(RuntimeError):self.invoke({},503)
        self.assertEqual(len(FakeClient.urls),1)
        self.assertNotIn('nexara',FakeClient.urls[0])

    def test_invalid_diarization_rejected(self):
        with self.assertRaises(RuntimeError):self.invoke({'text':'Текст','segments':[{'text':'Текст'}]})

if __name__=='__main__':unittest.main()
