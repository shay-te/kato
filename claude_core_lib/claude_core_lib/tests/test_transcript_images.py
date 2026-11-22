"""An image pasted into a chat, read back out of a real transcript file."""

from __future__ import annotations

import base64
import json
import tempfile
import unittest
from pathlib import Path

from claude_core_lib.claude_core_lib.helpers.transcript_images import (
    IMAGE_MEDIA_TYPES,
    MAX_IMAGE_INDEX,
    TranscriptImage,
    find_transcript_image,
)

PNG = b'\x89PNG\r\n\x1a\nfirst'
JPEG = b'\xff\xd8\xffsecond'
RECORD = 'f54ce4d7-fe7c-4922-b18a-cca493da3d6b'


def _image(media_type: str, data: bytes | str) -> dict:
    payload = data if isinstance(data, str) else base64.b64encode(data).decode('ascii')
    return {'type': 'image', 'source': {'type': 'base64', 'media_type': media_type, 'data': payload}}


def _user(uuid: str, *blocks) -> dict:
    return {'type': 'user', 'uuid': uuid, 'message': {'role': 'user', 'content': list(blocks)}}


class FindTranscriptImageTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix='transcript-images-')
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def _transcript(self, name: str, *records) -> str:
        path = self.root / f'{name}.jsonl'
        path.write_text(''.join(
            (record if isinstance(record, str) else json.dumps(record)) + '\n' for record in records
        ), encoding='utf-8')
        return str(path)

    def test_each_image_of_a_record_by_its_place_among_the_images(self) -> None:
        path = self._transcript(
            'chat',
            {'type': 'assistant', 'uuid': 'aaaaaaaa-0000', 'message': {'content': [{'type': 'text', 'text': 'hi'}]}},
            _user(RECORD, {'type': 'text', 'text': 'look'}, _image('image/png', PNG), _image('image/jpeg', JPEG)),
        )

        self.assertEqual(find_transcript_image([path], RECORD, 0), TranscriptImage('image/png', PNG))
        self.assertEqual(find_transcript_image([path], RECORD, 1), TranscriptImage('image/jpeg', JPEG))
        self.assertIsNone(find_transcript_image([path], RECORD, 2))

    def test_an_earlier_chat_of_the_task_is_searched_too(self) -> None:
        current = self._transcript('current', _user('bbbbbbbb-1111', {'type': 'text', 'text': 'later'}))
        earlier = self._transcript('earlier', _user(RECORD, _image('image/webp', b'RIFFwebp')))

        self.assertEqual(find_transcript_image([current, earlier], RECORD, 0).media_type, 'image/webp')

    def test_the_first_transcript_holding_the_record_answers(self) -> None:
        first = self._transcript('first', _user(RECORD, _image('image/png', PNG)))
        second = self._transcript('second', _user(RECORD, _image('image/jpeg', JPEG)))

        self.assertEqual(find_transcript_image([first, second], RECORD, 0).data, PNG)

    def test_a_line_that_only_mentions_the_id_is_not_the_record(self) -> None:
        path = self._transcript(
            'chat',
            {'type': 'assistant', 'uuid': 'cccccccc-2222', 'parentUuid': RECORD, 'message': {'content': []}},
            '{"broken json mentioning ' + RECORD,
            _user(RECORD, _image('image/png', PNG)),
        )

        self.assertEqual(find_transcript_image([path], RECORD, 0).data, PNG)

    def test_never_an_svg_or_any_type_a_browser_could_run(self) -> None:
        path = self._transcript('chat', _user(
            RECORD, _image('image/svg+xml', b'<svg onload=alert(1)>'), _image('text/html', b'<b>'),
        ))

        self.assertIsNone(find_transcript_image([path], RECORD, 0))
        self.assertIsNone(find_transcript_image([path], RECORD, 1))
        self.assertEqual(IMAGE_MEDIA_TYPES, {'image/png', 'image/jpeg', 'image/gif', 'image/webp'})

    def test_bytes_that_are_not_base64_or_not_inline_are_no_image(self) -> None:
        url_source = {'type': 'image', 'source': {'type': 'url', 'media_type': 'image/png', 'url': 'https://x'}}
        path = self._transcript('chat', _user(
            RECORD, _image('image/png', '%%% not base64 %%%'), url_source, _image('image/png', ''),
            {'type': 'image', 'source': 'nonsense'},
        ))

        for index in range(4):
            self.assertIsNone(find_transcript_image([path], RECORD, index), index)

    def test_a_record_with_no_content_list_has_no_image(self) -> None:
        path = self._transcript('chat', {'type': 'user', 'uuid': RECORD, 'message': {'content': 'just text'}})

        self.assertIsNone(find_transcript_image([path], RECORD, 0))

    def test_ids_and_places_that_cannot_be_one_are_refused_before_any_read(self) -> None:
        path = self._transcript('chat', _user(RECORD, _image('image/png', PNG)))

        for record_id in ('', 'short', '../../etc/passwd', '"uuid":', None, 'x' * 80):
            self.assertIsNone(find_transcript_image([path], record_id, 0), record_id)
        for index in (-1, MAX_IMAGE_INDEX + 1, 'one', None):
            self.assertIsNone(find_transcript_image([path], RECORD, index), index)
        self.assertEqual(find_transcript_image([path], f'  {RECORD} ', '0').data, PNG)

    def test_a_missing_file_or_no_files_is_no_image(self) -> None:
        self.assertIsNone(find_transcript_image([str(self.root / 'gone.jsonl')], RECORD, 0))
        self.assertIsNone(find_transcript_image([], RECORD, 0))
        self.assertIsNone(find_transcript_image(None, RECORD, 0))


if __name__ == '__main__':
    unittest.main()
