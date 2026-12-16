import json

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase
from django.urls import reverse

from bom.forms import SubAssemblyForm
from bom.models import SubAssembly, SubAssemblyLineItem, Team


class AssemblyReferenceTests(TestCase):
    def setUp(self):
        user = User.objects.create_user(username='assembly-reference-test')
        self.team = Team.objects.create(name='Reference test')
        self.team.users.add(user)
        self.client.force_login(user)
        self.project = self.assembly('PROJECT', is_toplevel=True)
        self.other = self.assembly('OTHER', is_toplevel=True)

    def assembly(self, reference, **kwargs):
        return SubAssembly.objects.create(
            reference=reference, name=reference, revision='1.0.0', team=self.team, **kwargs
        )

    def test_constraint_is_scoped_to_project_and_includes_root(self):
        self.assembly('SHARED', project=self.project)
        self.assembly('SHARED', project=self.other)
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.assembly('SHARED', project=self.project)
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.assembly('PROJECT', project=self.project)

    def test_edit_form_reports_duplicate_reference(self):
        first = self.assembly('FIRST', project=self.project)
        second = self.assembly('SECOND', project=self.project)
        form = SubAssemblyForm(
            data={'reference': first.reference, 'name': second.name, 'revision': second.revision},
            instance=second,
        )
        self.assertFalse(form.is_valid())
        self.assertIn('reference', form.errors)

    def test_api_edit_rejects_duplicate_reference(self):
        first = self.assembly('FIRST', project=self.project)
        second = self.assembly('SECOND', project=self.project)
        response = self.client.patch(
            reverse('subassembly-detail', args=[second.pk]),
            data=json.dumps({'reference': first.reference}),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn('reference', response.json())
        second.refresh_from_db()
        self.assertEqual(second.reference, 'SECOND')

    def test_copy_prompts_for_each_conflict_and_rejects_duplicate_replacements(self):
        source = self.assembly('SOURCE', project=self.project)
        child = self.assembly('CHILD', project=self.project)
        source.instructions = 'Use `SOURCE` with `CHILD`.'
        source.save()
        SubAssemblyLineItem.objects.create(subassembly=source, child_subassembly=child, notes='See `CHILD`.')
        self.assembly('SOURCE', project=self.other)
        self.assembly('CHILD', project=self.other)
        url = reverse('bom:assembly_copy_into')

        def copy(references):
            return self.client.post(url, {
                'source_id': source.pk, 'target_parent_id': self.other.pk, 'references': json.dumps(references),
            })

        response = copy({})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()['source_id'], source.pk)
        response = copy({str(source.pk): 'SOURCE-COPY'})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()['source_id'], child.pk)
        self.assertFalse(SubAssembly.objects.filter(project=self.other, reference='SOURCE-COPY').exists())
        response = copy({str(source.pk): 'SOURCE-COPY', str(child.pk): 'SOURCE-COPY'})
        self.assertEqual(response.status_code, 409)
        response = copy({str(source.pk): 'SOURCE-COPY', str(child.pk): 'CHILD-COPY'})
        self.assertEqual(response.status_code, 200)
        copied = SubAssembly.objects.get(pk=response.json()['id'])
        self.assertEqual(copied.instructions, 'Use `SOURCE-COPY` with `CHILD-COPY`.')
        self.assertTrue(SubAssemblyLineItem.objects.filter(
            subassembly=copied, child_subassembly__reference='CHILD-COPY', notes='See `CHILD-COPY`.'
        ).exists())

    def test_copy_rejects_invalid_replacement(self):
        source = self.assembly('SOURCE', project=self.project)
        with self.assertRaises(ValidationError):
            source.copy_subtree_into(self.other, references={str(source.pk): 'invalid name'})


class AssemblyReferenceMigrationTests(TransactionTestCase):
    migrate_from = ('bom', '0029_remix_deletion')
    migrate_to = ('bom', '0030_unique_assembly_reference_per_project')

    def test_migration_renames_duplicates_without_reusing_existing_references(self):
        executor = MigrationExecutor(connection)
        executor.migrate([self.migrate_from])
        old_apps = executor.loader.project_state([self.migrate_from]).apps
        Team = old_apps.get_model('bom', 'Team')
        Assembly = old_apps.get_model('bom', 'SubAssembly')
        team = Team.objects.create(name='Migration test')
        project = Assembly.objects.create(reference='PROJECT', name='Project', revision='1.0.0', team=team)
        Assembly.objects.filter(pk=project.pk).update(project=project, is_toplevel=True)
        first = Assembly.objects.create(
            reference='SAME', name='First', revision='1.0.0', team=team, project=project
        )
        second = Assembly.objects.create(
            reference='SAME', name='Second', revision='1.0.0', team=team, project=project
        )
        Assembly.objects.create(reference='SAME-2', name='Existing', revision='1.0.0', team=team, project=project)
        Assembly.objects.create(reference='PROJECT', name='Duplicate', revision='1.0.0', team=team, project=project)
        try:
            executor = MigrationExecutor(connection)
            executor.migrate([self.migrate_to])
            self.assertEqual(SubAssembly.objects.get(pk=first.pk).reference, 'SAME')
            self.assertEqual(SubAssembly.objects.get(pk=second.pk).reference, 'SAME-3')
            self.assertEqual(SubAssembly.objects.get(pk=project.pk).reference, 'PROJECT')
            self.assertTrue(SubAssembly.objects.filter(project_id=project.pk, reference='PROJECT-2').exists())
        finally:
            MigrationExecutor(connection).migrate(MigrationExecutor(connection).loader.graph.leaf_nodes())
