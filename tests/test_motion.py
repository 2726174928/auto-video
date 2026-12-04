import unittest
import numpy as np
from pipeline.motion import score_window


class MotionTests(unittest.TestCase):
    def test_still_and_exposure_are_distinguished(self):
        frames=np.full((12,10,10),60,dtype=np.uint8)
        r=score_window(frames)
        self.assertFalse(r['first_three_changed'])
        self.assertEqual(r['leading_low_motion_frames'],11)
        exposure=frames+np.arange(12,dtype=np.uint8)[:,None,None]*5
        r=score_window(exposure)
        self.assertGreaterEqual(r['first_quarter_mean_mad'],4)
        self.assertEqual(r['first_quarter_exposure_compensated_mad'],0)

    def test_three_frames_excludes_fourth_frame(self):
        frames=np.zeros((12,10,10),dtype=np.uint8)
        frames[3:,:,5:]=100
        r=score_window(frames)
        self.assertFalse(r['first_three_changed'])
        self.assertTrue(r['first_quarter_below_4'])

    def test_moving_patch_and_cut_separation(self):
        frames=np.zeros((12,10,10),dtype=np.uint8)
        for i in range(12):frames[i,:,i%8:i%8+2]=200
        self.assertTrue(score_window(frames)['first_three_changed'])
        # Separate static shots do not acquire motion from their hard cut.
        film=np.concatenate([np.zeros((12,10,10),np.uint8),np.full((12,10,10),255,np.uint8)])
        self.assertEqual(score_window(film[:12])['first_quarter_mean_mad'],0)
        self.assertEqual(score_window(film[12:])['first_quarter_mean_mad'],0)

if __name__=='__main__':unittest.main()
