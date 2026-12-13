"""Guard the minified APK against MediaPipe and LiteRT-LM reflection/JNI shrinking failures."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from release import AI_JNI_METHODS, ai_message_descriptor, verify_ai_apk

MESSAGE = 'com.google.mediapipe.proto.MediaPipeLoggingProto$SystemInfo'
DESCRIPTOR = 'Lle3;'


def _class_dump(descriptor, heading, name, member_type):
    blocks = {
        'Static fields': '',
        'Instance fields': '',
        'Direct methods': '',
        'Virtual methods': '',
    }
    blocks[heading] = (
        f"    #0              : (in {descriptor})\n"
        f"      name          : '{name}'\n"
        f"      type          : '{member_type}'\n"
        f"      access        : 0x0001 (PUBLIC)\n"
    )
    return (
        f"Class #0            -\n"
        f"  Class descriptor  : '{descriptor}'\n"
        f"  Static fields     -\n{blocks['Static fields']}"
        f"  Instance fields   -\n{blocks['Instance fields']}"
        f"  Direct methods    -\n{blocks['Direct methods']}"
        f"  Virtual methods   -\n{blocks['Virtual methods']}"
    )


SYSTEM_INFO_DUMP = _class_dump(DESCRIPTOR, 'Instance fields', 'platform_', 'I')
JNI_DUMPS = [
    _class_dump(class_desc, heading, name, member_type)
    for class_desc, (heading, name, member_type) in AI_JNI_METHODS.items()
]
VALID_DUMP = '\n'.join([SYSTEM_INFO_DUMP, *JNI_DUMPS])


class AiReleaseTests(unittest.TestCase):
    def verify(self, dumps):
        with tempfile.TemporaryDirectory() as directory:
            apk = Path(directory) / 'test.apk'
            with zipfile.ZipFile(apk, 'w') as archive:
                archive.writestr('assets/irrelevant.dex', b'ignored')
                for i in range(len(dumps)):
                    archive.writestr('classes' + (str(i + 1) if i else '') + '.dex', b'dex')
            with patch('release.run', side_effect=dumps) as command:
                verify_ai_apk(apk, Path('/sdk/build-tools'), DESCRIPTOR)
                self.assertEqual(command.call_count, len(dumps))
                self.assertEqual(command.call_args.args[0], '/sdk/build-tools/dexdump')

    def test_unchanged_fields_need_no_mapping_entry(self):
        self.assertEqual(ai_message_descriptor(f'{MESSAGE} -> le3:\n'), DESCRIPTOR)
        self.assertEqual(ai_message_descriptor(f'{MESSAGE} -> {MESSAGE}:\n'),
                         'L' + MESSAGE.replace('.', '/') + ';')

    def test_missing_or_removed_message_is_rejected(self):
        for mapping in ['', f'{MESSAGE} -> R8$$REMOVED$$CLASS$$1:\n', 'other.Class -> a:\n']:
            with self.subTest(mapping=mapping), self.assertRaises(ValueError):
                ai_message_descriptor(mapping)

    def test_declared_members_are_verified_across_multiple_dex_files(self):
        self.verify([SYSTEM_INFO_DUMP, '\n'.join(JNI_DUMPS)])

    def test_missing_or_renamed_or_wrong_type_field_is_rejected(self):
        for dump in [VALID_DUMP.replace("'platform_'", "'a'"),
                     VALID_DUMP.replace("'I'", "'Z'"),
                     VALID_DUMP.replace(DESCRIPTOR, 'Lother/Class;')]:
            with self.subTest(dump=dump), self.assertRaises(ValueError):
                self.verify([dump])

    def test_missing_or_renamed_litertlm_jni_class_or_method_is_rejected(self):
        cases = [
            VALID_DUMP.replace('Lcom/google/ai/edge/litertlm/InputData$Audio;', 'La/b;'),
            VALID_DUMP.replace("'getText'", "'a'"),
            VALID_DUMP.replace("'([F)V'", "'()V'"),
            VALID_DUMP.replace('Lcom/google/ai/edge/litertlm/EmbeddingResponse;', 'La/c;'),
            VALID_DUMP.replace('Lcom/google/ai/edge/litertlm/LiteRtLmJniException;', 'La/d;'),
        ]
        for dump in cases:
            with self.subTest(dump=dump), self.assertRaises(ValueError):
                self.verify([dump])

    def test_static_field_or_method_reference_cannot_satisfy_guard(self):
        for dump in [VALID_DUMP.replace(SYSTEM_INFO_DUMP, _class_dump(DESCRIPTOR, 'Static fields', 'platform_', 'I')),
                     VALID_DUMP.replace(SYSTEM_INFO_DUMP, _class_dump(DESCRIPTOR, 'Direct methods', 'platform_', 'I'))]:
            with self.subTest(dump=dump), self.assertRaises(ValueError):
                self.verify([dump])

    def test_missing_dex_is_rejected(self):
        with self.assertRaises(ValueError):
            self.verify([])
