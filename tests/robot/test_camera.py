"""Intent (the task's goal): an offline camera input that hands over only the newest frame.
Later ask: reconnect by itself after a drop, including the measured kind where the phone's
Wi-Fi goes silent and no byte arrives."""
import time
import unittest

from standins import PHOTOS, CameraStandIn

from src.robot.camera import JpegSplitter, LatestFrame, MjpegReader


def part(jpeg):
    return b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + jpeg + b"\r\n"


def wait_for(condition):
    end = time.monotonic() + 5
    while not condition():
        if time.monotonic() > end:
            raise AssertionError("timed out")
        time.sleep(0.01)


class Splitting(unittest.TestCase):
    def test_pictures_come_out_whole_however_the_stream_is_cut(self):
        stream = b"".join(part(jpeg) for jpeg in PHOTOS)
        for size in (7, 4096, len(stream)):
            splitter, out = JpegSplitter(), []
            for i in range(0, len(stream), size):
                out += splitter.feed(stream[i:i + size])
            self.assertEqual(out, PHOTOS)

    def test_a_thumbnail_inside_the_header_does_not_end_the_picture(self):
        outer, thumbnail = PHOTOS[0], PHOTOS[1]
        payload = b"Exif\0\0" + thumbnail
        self.assertLess(len(payload), 0xFFFE)
        with_thumbnail = outer[:2] + b"\xff\xe1" + (len(payload) + 2).to_bytes(2, "big") + payload + outer[2:]
        self.assertEqual(JpegSplitter().feed(part(with_thumbnail)), [with_thumbnail])

    def test_fill_bytes_and_lengthless_markers_stay_inside_their_picture(self):
        photo = PHOTOS[0]
        for extra in (b"\xff\xff", b"\xff\x01", b"\xff\xd0"):
            marked = photo[:2] + extra + photo[2:]
            self.assertEqual(JpegSplitter().feed(part(marked) + part(PHOTOS[1])), [marked, PHOTOS[1]], extra)

    def test_a_false_start_of_picture_does_not_swallow_the_next_one(self):
        for junk in (b"\xff\xd8\xff\xd9", b"\xff\xd8\xff\xe0\x00\x00", b"\xff\xd8\xff\x00"):
            self.assertEqual(JpegSplitter().feed(junk + part(PHOTOS[0])), [PHOTOS[0]], junk)


class Newest(unittest.TestCase):
    def test_only_the_newest_frame_is_kept(self):
        box = LatestFrame()
        for i, jpeg in enumerate(PHOTOS):
            box.put(jpeg, float(i))
        frame = box.latest()
        self.assertEqual((frame.seq, frame.t, frame.jpeg), (5, 4.0, PHOTOS[4]))

    def test_reader_reconnects_after_the_camera_drops(self):
        camera, box, links = CameraStandIn(), LatestFrame(), []
        reader = MjpegReader(camera.url, box, time.monotonic, lambda up, why: links.append(up))
        try:
            reader.start()
            wait_for(lambda: box.latest())
            seen = box.latest().seq
            camera.mode = "down"
            wait_for(lambda: links == [True, False])
            self.assertIsNone(box.latest())
            camera.mode = "play"
            wait_for(lambda: box.latest() and box.latest().seq > seen)
            wait_for(lambda: links == [True, False, True])
        finally:
            reader.stop()
            camera.close()
            reader.join(5)

    def test_reader_reconnects_after_the_stream_goes_silent(self):
        camera, box, links = CameraStandIn(), LatestFrame(), []
        reader = MjpegReader(camera.url, box, time.monotonic, lambda up, why: links.append((up, why)))
        try:
            reader.start()
            wait_for(lambda: box.latest())
            seen = box.latest().seq
            camera.mode = "pause"
            wait_for(lambda: len(links) == 2)
            self.assertEqual(links, [(True, "first frame"), (False, "TimeoutError")])
            self.assertIsNone(box.latest())
            camera.mode = "play"
            wait_for(lambda: box.latest() and box.latest().seq > seen)
            wait_for(lambda: len(links) == 3)
            self.assertEqual(links[2], (True, "first frame"))
            # The silent stream was closed before the reconnect, so the one-viewer camera let it in.
            self.assertEqual(camera.busy_answers, 0)
        finally:
            reader.stop()
            camera.close()
            reader.join(5)


if __name__ == "__main__":
    unittest.main()
