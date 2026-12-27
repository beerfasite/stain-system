"""Failed/cancelled uploads must not leave files or live OpenSlide handles.

The API function is exercised directly so cancellation can occur during its
streaming read and background conversion. All files and registries are isolated.
"""

import asyncio
import io
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import AsyncMock, MagicMock, PropertyMock, patch

from fastapi import HTTPException, UploadFile

from backend import main


class UploadFailureTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        for name, value in {
            "UPLOAD_DIR": str(self.root),
            "slide_cache": {},
            "pyramid_cache": {},
            "overview_cache": {},
            "prewarm_overview": MagicMock(),
        }.items():
            context = patch.object(main, name, value)
            context.start()
            self.addCleanup(context.stop)

    def _upload(self):
        return UploadFile(filename="slide.png", file=io.BytesIO(b"test image payload"))

    def _assert_no_partial_upload(self):
        self.assertEqual(list(self.root.iterdir()), [], "Unfinished upload files must be removed")
        self.assertFalse(main.slide_cache)
        self.assertFalse(main.pyramid_cache)
        self.assertFalse(main.overview_cache)

    async def test_stream_read_failure_removes_already_written_chunk(self):
        upload = self._upload()
        upload.read = AsyncMock(side_effect=[b"partial image", OSError("upload stream interrupted")])
        with self.assertRaises(HTTPException) as failure:
            await main.upload_wsi(upload)
        self.assertEqual(failure.exception.status_code, 500)
        self._assert_no_partial_upload()

    async def test_stream_write_failure_removes_partially_created_file(self):
        class FullDiskWriter:
            def __init__(self, path, mode):
                self.stream = open(path, mode)

            def __enter__(self):
                return self

            def write(self, data):
                self.stream.write(data[:4])
                self.stream.flush()
                raise OSError("No space left on device")

            def __exit__(self, *args):
                self.stream.close()

        with patch.object(main, "open", FullDiskWriter, create=True):
            with self.assertRaises(HTTPException) as failure:
                await main.upload_wsi(self._upload())
        self.assertEqual(failure.exception.status_code, 500)
        self._assert_no_partial_upload()

    async def test_stream_cancellation_removes_already_written_chunk(self):
        upload = self._upload()
        upload.read = AsyncMock(side_effect=[b"partial image", asyncio.CancelledError()])
        with self.assertRaises(asyncio.CancelledError):
            await main.upload_wsi(upload)
        self._assert_no_partial_upload()

    async def test_conversion_cancellation_removes_worker_output_after_it_finishes(self):
        started = threading.Event()
        release = threading.Event()
        finished = threading.Event()

        def convert(source, destination):
            started.set()
            try:
                if not release.wait(timeout=5):
                    raise RuntimeError("test did not release conversion worker")
                Path(destination).write_bytes(b"late conversion output")
            finally:
                finished.set()

        with patch.object(main.openslide, "OpenSlide", side_effect=main.openslide.OpenSlideError("needs conversion")), \
                patch.object(main, "convert_to_pyramid", side_effect=convert):
            task = asyncio.create_task(main.upload_wsi(self._upload()))
            try:
                self.assertTrue(await asyncio.to_thread(started.wait, 2))
                task.cancel()
                # Deliver cancellation while the conversion thread is still alive.
                await asyncio.sleep(0)
                task.cancel()
                await asyncio.sleep(0)
                release.set()
                with self.assertRaises(asyncio.CancelledError):
                    await task
                self.assertTrue(await asyncio.to_thread(finished.wait, 2))
            finally:
                release.set()
                await asyncio.gather(task, return_exceptions=True)
        self._assert_no_partial_upload()

    async def test_conversion_failure_removes_partial_pyramid_and_source(self):
        def convert(source, destination):
            Path(destination).write_bytes(b"partial pyramid")
            raise OSError("conversion ran out of disk space")

        with patch.object(main.openslide, "OpenSlide", side_effect=main.openslide.OpenSlideError("needs conversion")), \
                patch.object(main, "convert_to_pyramid", side_effect=convert):
            with self.assertRaises(HTTPException) as failure:
                await main.upload_wsi(self._upload())
        self.assertEqual(failure.exception.status_code, 500)
        self.assertIn("转换失败", failure.exception.detail)
        self._assert_no_partial_upload()

    async def test_direct_metadata_failure_closes_unregistered_slide(self):
        slide = MagicMock()
        type(slide).dimensions = PropertyMock(side_effect=ValueError("invalid slide metadata"))
        with patch.object(main.openslide, "OpenSlide", return_value=slide):
            with self.assertRaises(HTTPException):
                await main.upload_wsi(self._upload())
        slide.close.assert_called_once()
        self._assert_no_partial_upload()

    async def test_converted_metadata_failure_closes_unregistered_slide(self):
        slide = MagicMock()
        type(slide).dimensions = PropertyMock(side_effect=main.openslide.OpenSlideError("corrupt pyramid"))

        def convert(source, destination):
            Path(destination).write_bytes(b"corrupt converted image")

        with patch.object(main.openslide, "OpenSlide", side_effect=[
            main.openslide.OpenSlideError("needs conversion"), slide,
        ]), patch.object(main, "convert_to_pyramid", side_effect=convert):
            with self.assertRaises(HTTPException):
                await main.upload_wsi(self._upload())
        slide.close.assert_called_once()
        self._assert_no_partial_upload()

    async def test_successful_upload_keeps_file_and_open_slide(self):
        slide = MagicMock()
        slide.dimensions = (1024, 768)
        slide.level_count = 1
        with patch.object(main.openslide, "OpenSlide", return_value=slide):
            response = await main.upload_wsi(self._upload())
        self.assertEqual(response["dimensions"], (1024, 768))
        self.assertIs(main.slide_cache[response["file_id"]], slide)
        source = Path(main.pyramid_cache[response["file_id"]])
        self.assertEqual(source.read_bytes(), b"test image payload")
        slide.close.assert_not_called()

    async def test_successful_conversion_keeps_original_and_registered_pyramid(self):
        slide = MagicMock()
        slide.dimensions = (1024, 768)
        slide.level_count = 3

        def convert(source, destination):
            Path(destination).write_bytes(b"complete pyramid")

        with patch.object(main.openslide, "OpenSlide", side_effect=[
            main.openslide.OpenSlideError("needs conversion"), slide,
        ]), patch.object(main, "convert_to_pyramid", side_effect=convert):
            response = await main.upload_wsi(self._upload())
        self.assertEqual(response["level_count"], 3)
        file_id = response["file_id"]
        self.assertIs(main.slide_cache[file_id], slide)
        self.assertEqual(Path(main.pyramid_cache[file_id]).read_bytes(), b"complete pyramid")
        self.assertEqual((self.root / f"{file_id}_slide.png").read_bytes(), b"test image payload")
        slide.close.assert_not_called()


if __name__ == "__main__":
    unittest.main()
