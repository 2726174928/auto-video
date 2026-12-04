"""Real tiny synthetic fixtures; never use real input or call paid APIs."""
from pathlib import Path
import tempfile
import unittest
from pipeline.config import executable
from pipeline.media import run, probe, render_proxy, mux
from pipeline.verify import decode


class MediaIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:cls.ff=executable("ffmpeg");executable("ffprobe")
        except FileNotFoundError as exc:raise unittest.SkipTest(str(exc))

    def test_slow_proxy_frame_count_and_mux_audio(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);source=root/"source.mp4";out=root/"proxy.mp4";audio=root/"audio.wav";final=root/"final.mp4"
            run([self.ff,"-v","error","-f","lavfi","-i","testsrc2=size=96x160:rate=30","-t",2,"-c:v","libx264",source])
            render_proxy(source,.2,30,.5,out,filters="scale=96:160")
            v=next(x for x in probe(out)["streams"] if x["codec_type"]=="video")
            self.assertEqual(int(v["nb_frames"]),30)
            run([self.ff,"-v","error","-f","lavfi","-i","sine=frequency=330:sample_rate=48000","-t",1,audio])
            mux(out,audio,final);result=decode(final)
            self.assertEqual(result["full_decode"],"passed")
            self.assertEqual(sum(x["codec_type"]=="audio" for x in result["metadata"]["streams"]),1)
            with self.assertRaises(FileExistsError):mux(out,audio,final)

if __name__=="__main__":unittest.main()
