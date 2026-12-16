from django.contrib.auth.models import User
from django.db.models import ProtectedError
from django.test import TestCase
from django.urls import reverse

from bom.models import SubAssembly, SubAssemblyLineItem, Team


class AssemblyDeletionTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='deletion-test')
        self.team = Team.objects.create(name='Deletion test team')
        self.team.users.add(self.user)
        self.client.force_login(self.user)
        self.project = self.assembly('PROJECT', is_toplevel=True)
        self.other_project = self.assembly('OTHER', is_toplevel=True)

    def assembly(self, reference, **kwargs):
        return SubAssembly.objects.create(
            reference=reference, name=reference, revision='1.0.0', team=self.team, **kwargs
        )

    def delete(self, assembly):
        return self.client.delete(reverse('subassembly-detail', args=[assembly.pk]))

    def test_deleting_project_removes_its_assemblies_and_preserves_surviving_ancestry(self):
        source = self.assembly('SOURCE', project=self.other_project)
        middle = self.assembly('MIDDLE', project=self.project, original=source)
        child = self.assembly('CHILD', project=self.project, original=middle)
        survivor = self.assembly('SURVIVOR', project=self.other_project, original=child)
        SubAssemblyLineItem.objects.create(subassembly=self.project, child_subassembly=middle)
        SubAssemblyLineItem.objects.create(subassembly=middle, child_subassembly=child)

        response = self.delete(self.project)

        self.assertEqual(response.status_code, 204)
        self.assertFalse(SubAssembly.objects.filter(pk__in=[self.project.pk, middle.pk, child.pk]).exists())
        survivor.refresh_from_db()
        self.assertEqual(survivor.original_id, source.pk)
        self.assertTrue(survivor.original_deleted)
        self.assertFalse(source.forks.filter(pk__in=[middle.pk, child.pk]).exists())

    def test_deleting_middle_remix_relinks_and_marks_its_fork(self):
        source = self.assembly('SOURCE', project=self.project)
        middle = self.assembly('MIDDLE', project=self.project, original=source)
        child = self.assembly('CHILD', project=self.other_project, original=middle)
        SubAssemblyLineItem.objects.create(subassembly=self.project, child_subassembly=middle)

        response = self.delete(middle)

        self.assertEqual(response.status_code, 204)
        child.refresh_from_db()
        self.assertEqual(child.original_id, source.pk)
        self.assertTrue(child.original_deleted)
        self.assertFalse(SubAssemblyLineItem.objects.filter(child_subassembly_id=middle.pk).exists())
        self.assertTrue(SubAssembly.objects.filter(pk=self.project.pk).exists())

    def test_deleting_original_uses_global_placeholder(self):
        source = self.assembly('SOURCE', project=self.project)
        child = self.assembly('CHILD', project=self.other_project, original=source)

        self.assertEqual(self.delete(source).status_code, 204)

        child.refresh_from_db()
        self.assertTrue(child.original.is_deleted_placeholder)
        self.assertEqual(child.original.name, 'Deleted subassembly')
        self.assertTrue(child.original_deleted)
        response = self.client.get(reverse('bom:assembly_editor_update', args=[child.pk]))
        self.assertContains(response, 'Deleted subassembly')
        self.assertContains(response, 'original remix source was deleted')
        self.assertNotContains(response, reverse('bom:assembly_editor_update', args=[child.original_id]))

    def test_queryset_deletion_relinks_multiple_generations(self):
        source = self.assembly('SOURCE', project=self.project)
        middle = self.assembly('MIDDLE', project=self.project, original=source)
        child = self.assembly('CHILD', project=self.other_project, original=middle)

        SubAssembly.objects.filter(pk__in=[source.pk, middle.pk]).delete()

        child.refresh_from_db()
        self.assertTrue(child.original.is_deleted_placeholder)
        self.assertTrue(child.original_deleted)

    def test_placeholder_cannot_be_deleted(self):
        placeholder = SubAssembly.objects.get(is_deleted_placeholder=True)
        with self.assertRaises(ProtectedError):
            placeholder.delete()

    def test_copy_of_a_relinked_remix_has_a_live_immediate_original(self):
        source = self.assembly('SOURCE', project=self.project)
        middle = self.assembly('MIDDLE', project=self.project, original=source)
        child = self.assembly('CHILD', project=self.other_project, original=middle)
        self.delete(middle)
        child.refresh_from_db()

        copied = child.copy_subtree_into(self.project, references={str(child.pk): 'CHILD-COPY'})

        self.assertEqual(copied.original_id, child.pk)
        self.assertFalse(copied.original_deleted)

    def test_projectless_remix_is_not_linked_from_source(self):
        source = self.assembly('SOURCE', project=self.project)
        detached = self.assembly('DETACHED', original=source)

        response = self.client.get(reverse('bom:assembly_editor_update', args=[source.pk]))

        self.assertNotContains(response, reverse('bom:assembly_editor_update', args=[detached.pk]))
        self.assertEqual(
            self.client.get(reverse('bom:assembly_editor_update', args=[detached.pk])).status_code, 404
        )

    def test_editor_detail_tabs_keep_feedback_in_the_assembly_form(self):
        source = self.assembly('SOURCE', project=self.project, original=self.other_project)
        fork = self.assembly('FORK', project=self.other_project, original=source)
        SubAssemblyLineItem.objects.create(subassembly=self.project, child_subassembly=source)
        url = reverse('bom:assembly_editor_update', args=[source.pk])

        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        assembly_form = response.content.decode().split('<form id="bomando-assembly-form"', 1)[1].split('</form>', 1)[0]
        for panel in ('remix-of', 'remixed-as', 'used-by', 'feedback'):
            self.assertIn(f'href="#{panel}"', assembly_form)
            self.assertIn(f'id="{panel}"', assembly_form)
        self.assertLess(assembly_form.index('name="shared"'), assembly_form.index('id="assembly-details-tabs"'))
        self.assertLess(assembly_form.index('id="assembly-details-tabs"'), assembly_form.index('name="spec"'))
        self.assertIn('name="review_notes"', assembly_form)
        self.assertIn(reverse('bom:assembly_editor_update', args=[self.other_project.pk]), assembly_form)
        self.assertIn(reverse('bom:assembly_editor_update', args=[fork.pk]), assembly_form)
        self.assertIn(reverse('bom:assembly_editor_update', args=[self.project.pk]), assembly_form)

        prefix = response.context['formset'].prefix
        response = self.client.post(url, {
            'reference': source.reference,
            'name': source.name,
            'revision': source.revision,
            'shared': 'False',
            'review_notes': 'Check the wiring.',
            f'{prefix}-TOTAL_FORMS': '0',
            f'{prefix}-INITIAL_FORMS': '0',
            f'{prefix}-MIN_NUM_FORMS': '0',
            f'{prefix}-MAX_NUM_FORMS': '1000',
        })
        self.assertEqual(response.status_code, 302)
        source.refresh_from_db()
        self.assertEqual(source.review_notes, 'Check the wiring.')
