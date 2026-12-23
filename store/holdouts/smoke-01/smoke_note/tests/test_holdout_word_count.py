from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestHoldoutWordCount(TransactionCase):
    # @ac AC-2
    def test_counts_words(self):
        note = self.env["smoke.note"].create({"name": "n", "body": "one two  three\nfour"})
        self.assertEqual(note.word_count, 4)
        # Tabs and newlines only: split(" ") gives 1 here, the whitespace rule gives 3.
        note = self.env["smoke.note"].create({"name": "n", "body": "a\tb\nc"})
        self.assertEqual(note.word_count, 3)

    # @ac AC-3
    def test_empty_body(self):
        note = self.env["smoke.note"].create({"name": "n"})
        self.assertEqual(note.word_count, 0)
        note.body = "   "
        self.assertEqual(note.word_count, 0)

    # @ac AC-4
    def test_recomputed_on_write(self):
        note = self.env["smoke.note"].create({"name": "n", "body": "a b"})
        note.write({"body": "a b c"})
        self.assertEqual(note.word_count, 3)

    # @ac AC-1
    def test_field_is_stored(self):
        field = self.env["smoke.note"]._fields["word_count"]
        self.assertTrue(field.store)
        self.assertEqual(field.type, "integer")
