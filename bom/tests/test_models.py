from django.apps import apps
from django.db import connection, models as django_models
from django.test import TestCase, TransactionTestCase
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse_lazy

from bom import models
from bom.tests import factories
from bom.templatetags.markdown_render import as_markdown


class ModelTests(TestCase):

    def test_models(self):
        team = models.Team.objects.create(name="Test Team")

        # Parts
        # ID / Primary Key
        # Reference (ie. M8-BOLT-20MM-BZP)
        # Name (ie. M8 20MM BZP Bolt)
        # Classification (dropdown of type of part, fixing, ordered, ordered and reworked, more to be added)
        # Description (255 char text string)
        # Created Timestamp
        # Updated Timestamp
        # Part Sources [1-n]
        part = models.Part.objects.create(reference="P1", name="Part 1", spec="This is a test part", team=team)
        self.assertIsNotNone(part)
        self.assertGreater(models.Part.objects.all().count(), 0)

        # Part Source
        # Primary Key
        # Part ID
        # URL
        # Lead Time
        # Created Timestamp
        # Updated Timestamp
        # Single Unit RRP (ex VAT)
        # minimum_order Quantity
        partsource = models.PartSource.objects.create(part=part, url="https://example.com", lead_time=7,
                                                      rrp=1.00, minimum_order=10)
        self.assertIsNotNone(partsource)
        self.assertEqual(partsource.part, part)
        self.assertGreater(models.PartSource.objects.all().count(), 0)

        # Sub Assembly
        # Name
        # Description
        # Revision (e.g. semver 1.2.3)
        # Explosion Date (e.g 2010)
        # Is Top Level
        # Created Timestamp
        # Updated Timestamp
        # List of Sub Assembly Line Item
        subassembly = models.SubAssembly.objects.create(reference="MAIN", name="Main Product Assembly",
                                                        revision="1.0", is_toplevel=True, team=team)
        subassembly2 = models.SubAssembly.objects.create(reference="LEG", name="Leg of Main Product", revision="1.0",
                                                         is_toplevel=False, team=team, project=subassembly)
        subassembly3 = models.SubAssembly.objects.create(reference="SHELF", name="Shelf of Main Product", revision="1.0",
                                                         is_toplevel=False, team=team, project=subassembly)
        self.assertIsNotNone(subassembly)
        self.assertGreater(models.SubAssembly.objects.all().count(), 0)

        # Sub Assembly Line Item
        # Part OR Sub Assembly Reference
        # Quantity
        # Notes
        subline = models.SubAssemblyLineItem.objects.create(child_part=part, subassembly=subassembly, quantity=10,
                                                            notes="We need a lot of these")
        subline2 = models.SubAssemblyLineItem.objects.create(child_subassembly=subassembly2, subassembly=subassembly,
                                                             quantity=3, notes="For stability")
        subline3 = models.SubAssemblyLineItem.objects.create(child_part=part, subassembly=subassembly2, quantity=10,
                                                            notes="We need a lot of legs")
        subline4 = models.SubAssemblyLineItem.objects.create(child_subassembly=subassembly2, subassembly=subassembly3,
                                                             quantity=3, notes="For stability")

        self.assertIn(subline, subassembly.line_items.all())
        self.assertIn(subline2, subassembly.line_items.all())
        self.assertIn(subline3, subassembly2.line_items.all())
        self.assertIn(subline4, subassembly3.line_items.all())

        self.assertIn(subline2, subassembly2.child_subassembly.all())
        self.assertIn(subline4, subassembly2.child_subassembly.all())

        self.assertIn(subassembly, part.find_using_assemblies())
        self.assertIn(subassembly2, part.find_using_assemblies())

        self.assertEqual(models.SubAssemblyLineItem.objects.all().count(), 4)

        # Create some parts and add them to a deal
        ps = [factories.PartFactory() for x in range(5)]
        deal = factories.DealFactory()

        for p in ps:
            factories.DealLineItemFactory(part=p, deal=deal)

        # Check the data makes sense
        self.assertEqual(deal.parts.count(), len(ps))
        for dl in deal.deallineitem_set.all():
            self.assertIn(dl.part, ps)
            self.assertGreater(dl.quantity, 0)


class SubAssemblyForkTests(TestCase):
    def setUp(self):
        self.team = models.Team.objects.create(name='Fork Team')
        self.part = models.Part.objects.create(reference='PART-FORK-1', name='Part Fork 1', team=self.team)

        self.root = models.SubAssembly.objects.create(
            reference='PROJECT-A', name='Project A', revision='1.0.0', is_toplevel=True, team=self.team
        )
        self.branch_a = models.SubAssembly.objects.create(
            reference='BRANCH-A', name='Branch A', revision='1.0.0', is_toplevel=False, team=self.team, project=self.root
        )
        self.branch_b = models.SubAssembly.objects.create(
            reference='BRANCH-B', name='Branch B', revision='1.0.0', is_toplevel=False, team=self.team, project=self.root
        )
        self.shared = models.SubAssembly.objects.create(
            reference='SHARED-1', name='Shared 1', revision='1.0.0', is_toplevel=False, team=self.team, project=self.root
        )

        models.SubAssemblyLineItem.objects.create(subassembly=self.root, child_subassembly=self.branch_a, quantity=1)
        models.SubAssemblyLineItem.objects.create(subassembly=self.root, child_subassembly=self.branch_b, quantity=1)
        models.SubAssemblyLineItem.objects.create(subassembly=self.branch_a, child_subassembly=self.shared, quantity=2)
        models.SubAssemblyLineItem.objects.create(subassembly=self.branch_b, child_subassembly=self.shared, quantity=3)
        models.SubAssemblyLineItem.objects.create(subassembly=self.shared, child_part=self.part, quantity=4)

        models.Attachment.objects.create(
            content_object=self.root,
            attachment_file=SimpleUploadedFile('root-note.txt', b'root-note-content', content_type='text/plain')
        )
        models.Attachment.objects.create(
            content_object=self.shared,
            attachment_file=SimpleUploadedFile('shared-note.txt', b'shared-note-content', content_type='text/plain')
        )

    def test_copy_tree_copies_project_graph(self):
        copied_root = self.root.copy_tree(new_reference='PROJECT-A-COPY')

        self.assertNotEqual(copied_root.id, self.root.id)
        self.assertEqual(copied_root.reference, 'PROJECT-A-COPY')
        self.assertTrue(copied_root.is_toplevel)
        self.assertEqual(copied_root.project_id, copied_root.id)
        self.assertEqual(copied_root.original_id, self.root.id)

        copied_nodes = models.SubAssembly.objects.filter(project=copied_root)
        self.assertEqual(copied_nodes.count(), 4)

        copied_shared = models.SubAssembly.objects.filter(project=copied_root, original=self.shared)
        self.assertEqual(copied_shared.count(), 1)

        copied_branch_a = models.SubAssembly.objects.get(project=copied_root, original=self.branch_a)
        copied_branch_b = models.SubAssembly.objects.get(project=copied_root, original=self.branch_b)
        copied_shared_node = copied_shared.first()

        self.assertEqual(
            models.SubAssemblyLineItem.objects.filter(
                subassembly=copied_branch_a,
                child_subassembly=copied_shared_node,
                quantity=2
            ).count(),
            1
        )
        self.assertEqual(
            models.SubAssemblyLineItem.objects.filter(
                subassembly=copied_branch_b,
                child_subassembly=copied_shared_node,
                quantity=3
            ).count(),
            1
        )

    def test_copy_tree_uses_target_reference_for_fork_root(self):
        copied_root = self.root.copy_tree(new_reference='PROJECT-A-FORK')

        self.assertEqual(copied_root.reference, 'PROJECT-A-FORK')
        self.assertEqual(copied_root.forked, self.root)
        self.assertEqual(copied_root.forked_reference_with_project, self.root.reference)

        copied_branch = models.SubAssembly.objects.get(project=copied_root, original=self.branch_a)
        self.assertEqual(copied_branch.forked, self.branch_a)
        self.assertEqual(copied_branch.forked_reference_with_project, f'{self.branch_a.reference} ({self.root.reference})')

    def test_copy_subtree_into_other_project_links_to_target_parent(self):
        other = models.SubAssembly.objects.create(
            reference='PROJECT-B', name='Project B', revision='1.0.0', is_toplevel=True, team=self.team
        )
        other.project = other
        other.save()

        copied = self.branch_a.copy_subtree_into(other)

        self.assertEqual(copied.project, other)
        self.assertFalse(copied.is_toplevel)
        self.assertEqual(copied.original, self.branch_a)
        self.assertTrue(models.SubAssemblyLineItem.objects.filter(
            subassembly=other, child_subassembly=copied).exists())
        copied_shared = models.SubAssembly.objects.get(project=other, original=self.shared)
        self.assertTrue(models.SubAssemblyLineItem.objects.filter(
            subassembly=copied, child_subassembly=copied_shared, quantity=2).exists())
        self.assertTrue(models.SubAssemblyLineItem.objects.filter(
            subassembly=copied_shared, child_part=self.part, quantity=4).exists())

    def test_copy_tree_preserves_pcb_project_and_shared_pcb_child(self):
        project = models.PCBSubAssembly.objects.create(
            reference='PCB-PROJECT', name='PCB Project', revision='1.0.0', is_toplevel=True, team=self.team
        )
        board = models.PCBSubAssembly.objects.create(
            reference='BOARD', name='Board', revision='1.0.0', project=project, team=self.team
        )
        branch = models.SubAssembly.objects.create(
            reference='BRANCH', name='Branch', revision='1.0.0', project=project, team=self.team
        )
        models.SubAssemblyLineItem.objects.create(subassembly=project, child_subassembly=board)
        models.SubAssemblyLineItem.objects.create(subassembly=project, child_subassembly=branch)
        models.SubAssemblyLineItem.objects.create(subassembly=branch, child_subassembly=board)

        copied = project.copy_tree(new_reference='PCB-FORK')

        self.assertTrue(models.PCBSubAssembly.objects.filter(pk=copied.pk).exists())
        copied_board = models.SubAssembly.objects.get(project=copied, original=board)
        copied_branch = models.SubAssembly.objects.get(project=copied, original=branch)
        self.assertTrue(models.PCBSubAssembly.objects.filter(pk=copied_board.pk).exists())
        self.assertFalse(models.PCBSubAssembly.objects.filter(pk=copied_branch.pk).exists())
        self.assertEqual(models.SubAssemblyLineItem.objects.filter(child_subassembly=copied_board).count(), 2)
        project.refresh_from_db()
        board.refresh_from_db()
        self.assertEqual(project.reference, 'PCB-PROJECT')
        self.assertEqual(board.project_id, project.pk)

    def test_copy_pcb_subtree_preserves_pcb_types_and_source(self):
        board = models.PCBSubAssembly.objects.create(
            reference='BOARD', name='Board', revision='1.0.0', project=self.root, team=self.team
        )
        nested_board = models.PCBSubAssembly.objects.create(
            reference='NESTED-BOARD', name='Nested board', revision='1.0.0', project=self.root, team=self.team
        )
        models.SubAssemblyLineItem.objects.create(subassembly=board, child_subassembly=nested_board)
        models.SubAssemblyLineItem.objects.create(subassembly=nested_board, child_part=self.part, quantity=2)
        models.Attachment.objects.create(
            content_object=models.SubAssembly.objects.get(pk=board.pk),
            attachment_file=SimpleUploadedFile('board-note.txt', b'board-note', content_type='text/plain')
        )
        target = models.SubAssembly.objects.create(
            reference='TARGET', name='Target', revision='1.0.0', is_toplevel=True, team=self.team
        )

        copied = board.copy_subtree_into(target)

        self.assertTrue(models.PCBSubAssembly.objects.filter(pk=copied.pk).exists())
        copied_child = models.SubAssembly.objects.get(project=target, original=nested_board)
        self.assertTrue(models.PCBSubAssembly.objects.filter(pk=copied_child.pk).exists())
        self.assertTrue(models.SubAssemblyLineItem.objects.filter(
            subassembly=target, child_subassembly=copied).exists())
        self.assertTrue(models.SubAssemblyLineItem.objects.filter(
            subassembly=copied_child, child_part=self.part, quantity=2).exists())
        copied_base = models.SubAssembly.objects.get(pk=copied.pk)
        copied_attachments = models.Attachment.objects.attachments_for_object(copied_base)
        self.assertEqual(copied_attachments.count(), 1)
        with copied_attachments.first().attachment_file.open('rb') as attachment:
            self.assertEqual(attachment.read(), b'board-note')
        board.refresh_from_db()
        self.assertEqual(board.project_id, self.root.pk)

    def test_copy_tree_resets_created_and_updated_timestamps(self):
        source_created = self.root.created
        source_updated = self.root.updated

        copied_root = self.root.copy_tree(new_reference='PROJECT-A-FORK-TIME')

        self.assertNotEqual(copied_root.created, source_created)
        self.assertNotEqual(copied_root.updated, source_updated)
        self.assertGreaterEqual(copied_root.updated, copied_root.created)

    def test_copy_tree_copies_attachments(self):
        copied_root = self.root.copy_tree(new_reference='PROJECT-A-COPY')
        copied_shared = models.SubAssembly.objects.get(project=copied_root, original=self.shared)

        copied_root_attachments = list(models.Attachment.objects.attachments_for_object(copied_root))
        copied_shared_attachments = list(models.Attachment.objects.attachments_for_object(copied_shared))

        self.assertEqual(len(copied_root_attachments), 1)
        self.assertEqual(len(copied_shared_attachments), 1)

        self.assertNotEqual(copied_root_attachments[0].pk, models.Attachment.objects.attachments_for_object(self.root).first().pk)
        self.assertNotEqual(copied_shared_attachments[0].pk, models.Attachment.objects.attachments_for_object(self.shared).first().pk)

        with copied_root_attachments[0].attachment_file.open('rb') as fh:
            self.assertEqual(fh.read(), b'root-note-content')
        with copied_shared_attachments[0].attachment_file.open('rb') as fh:
            self.assertEqual(fh.read(), b'shared-note-content')

    def test_markdown_reference_lookup_is_project_scoped(self):
        project_b = models.SubAssembly.objects.create(
            reference='PROJECT-B', name='Project B', revision='1.0.0', is_toplevel=True, team=self.team
        )
        shared_other_project = models.SubAssembly.objects.create(
            reference='SHARED-1',
            name='Shared Outside Project',
            revision='1.0.0',
            is_toplevel=False,
            team=self.team,
            project=project_b,
        )

        rendered = as_markdown('Use `SHARED-1` here', self.root)
        expected_url = str(reverse_lazy('bom:assembly_editor_update', kwargs={'pk': self.shared.id}))
        unexpected_url = str(reverse_lazy('bom:assembly_editor_update', kwargs={'pk': shared_other_project.id}))

        self.assertIn(expected_url, rendered)
        self.assertNotIn(unexpected_url, rendered)


class SubAssemblyInheritanceCopyTests(TransactionTestCase):
    def test_copy_preserves_multiple_inheritance_tables_and_fields(self):
        class CustomAssembly(models.SubAssembly):
            custom_value = django_models.CharField(max_length=100)

            class Meta:
                app_label = 'bom'

        class SpecializedAssembly(CustomAssembly):
            detail = django_models.IntegerField()

            class Meta:
                app_label = 'bom'

        class OtherAssembly(models.SubAssembly):
            other_value = django_models.CharField(max_length=100)

            class Meta:
                app_label = 'bom'

        classes = [CustomAssembly, SpecializedAssembly, OtherAssembly]
        try:
            with connection.schema_editor() as editor:
                for model in classes:
                    editor.create_model(model)

            team = models.Team.objects.create(name='Inheritance test team')
            project = models.SubAssembly.objects.create(
                reference='PROJECT', name='Project', revision='1.0.0', team=team, is_toplevel=True
            )
            source = SpecializedAssembly.objects.create(
                reference='SOURCE', name='Source', revision='1.0.0', team=team, project=project,
                custom_value='custom metadata', detail=42
            )
            sibling = OtherAssembly(subassembly_ptr_id=source.pk, other_value='other metadata')
            sibling.save_base(raw=True, force_insert=True)
            models.SubAssemblyLineItem.objects.create(subassembly=project, child_subassembly=source)

            copied_project = project.copy_tree(new_reference='PROJECT-COPY')

            copied = models.SubAssembly.objects.get(project=copied_project, original=source)
            self.assertEqual(CustomAssembly.objects.get(pk=copied.pk).custom_value, 'custom metadata')
            self.assertEqual(SpecializedAssembly.objects.get(pk=copied.pk).detail, 42)
            self.assertEqual(OtherAssembly.objects.get(pk=copied.pk).other_value, 'other metadata')
            source.refresh_from_db()
            self.assertEqual(source.custom_value, 'custom metadata')
            self.assertEqual(source.detail, 42)
            self.assertEqual(source.project_id, project.pk)

            target = models.SubAssembly.objects.create(
                reference='TARGET', name='Target', revision='1.0.0', team=team, is_toplevel=True
            )
            copied_subtree = source.copy_subtree_into(target)
            self.assertEqual(SpecializedAssembly.objects.get(pk=copied_subtree.pk).detail, 42)
            self.assertEqual(OtherAssembly.objects.get(pk=copied_subtree.pk).other_value, 'other metadata')

            special_project = SpecializedAssembly.objects.create(
                reference='SPECIAL', name='Special', revision='1.0.0', team=team, is_toplevel=True,
                custom_value='root metadata', detail=7
            )
            copied_root = special_project.copy_tree(new_reference='SPECIAL-COPY')
            self.assertEqual(CustomAssembly.objects.get(pk=copied_root.pk).custom_value, 'root metadata')
            self.assertEqual(SpecializedAssembly.objects.get(pk=copied_root.pk).detail, 7)
        finally:
            with connection.schema_editor() as editor:
                for model in reversed(classes):
                    editor.delete_model(model)
            for model in classes:
                apps.all_models['bom'].pop(model._meta.model_name, None)
            apps.clear_cache()

