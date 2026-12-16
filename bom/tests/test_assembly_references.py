import json
from datetime import timedelta

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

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

    def test_project_references_are_globally_unique_but_can_match_other_projects_children(self):
        other_team = Team.objects.create(name='Other team')
        with self.assertRaises(IntegrityError), transaction.atomic():
            SubAssembly.objects.create(
                reference='PROJECT', name='Duplicate', revision='1.0.0', team=other_team, is_toplevel=True
            )
        self.assembly('PROJECT', project=self.other)
        self.assembly('OTHER', project=self.project)

    def test_create_duplicate_project_reports_error(self):
        response = self.client.post(reverse('bom:assembly_editor_create'), {
            'reference': 'project', 'team': self.team.pk, 'is_toplevel': 'true',
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(SubAssembly.objects.filter(is_toplevel=True, reference='PROJECT').count(), 1)
        self.assertIn('another project', self.client.session['error_message'])

    def test_form_rejects_duplicate_project_reference(self):
        form = SubAssemblyForm(
            data={'reference': 'PROJECT', 'name': self.other.name, 'revision': self.other.revision,
                  'is_toplevel': 'on'},
            instance=self.other,
        )
        self.assertFalse(form.is_valid())
        self.assertIn('reference', form.errors)

    def test_api_rejects_duplicate_project_reference_and_promotion(self):
        child = self.assembly('PROJECT', project=self.other)
        url = reverse('subassembly-detail', args=[self.other.pk])
        response = self.client.patch(url, data=json.dumps({'reference': 'PROJECT'}), content_type='application/json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('reference', response.json())
        response = self.client.patch(
            reverse('subassembly-detail', args=[child.pk]),
            data=json.dumps({'is_toplevel': True}), content_type='application/json',
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn('reference', response.json())

    def test_copy_project_requires_unique_reference(self):
        self.project.instructions = 'Use `PROJECT`.'
        self.project.save()
        for reference in (None, 'OTHER'):
            with self.subTest(reference=reference), self.assertRaises(ValidationError):
                self.project.copy_tree(new_reference=reference)
        self.assertEqual(SubAssembly.objects.filter(is_toplevel=True).count(), 2)
        copied = self.project.copy_tree(new_reference='PROJECT-COPY')
        self.assertEqual(copied.reference, 'PROJECT-COPY')
        self.assertEqual(copied.instructions, 'Use `PROJECT-COPY`.')
        self.project.refresh_from_db()
        self.assertEqual(self.project.instructions, 'Use `PROJECT`.')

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

    def test_copy_entire_project_handles_conflicts_and_unused_assemblies(self):
        target_team = Team.objects.create(name='Copy target team')
        target_team.users.add(self.client.session.get('_auth_user_id'))
        target = SubAssembly.objects.create(
            reference='TARGET', name='Target', revision='1.0.0', team=target_team, is_toplevel=True
        )
        child = self.assembly('CHILD', project=self.project)
        other_child = self.assembly('BRANCH', project=self.project)
        shared = self.assembly('SHARED', project=self.project)
        unused = self.assembly('UNUSED', project=self.project)
        external = self.assembly('EXTERNAL', is_toplevel=True)
        external_shared = self.assembly('EXTERNAL-SHARED', project=external)
        external_child = self.assembly('EXTERNAL-CHILD', project=external)
        self.project.instructions = 'Use `PROJECT` with `CHILD`.'
        self.project.save()
        SubAssemblyLineItem.objects.create(subassembly=self.project, child_subassembly=child, notes='See `CHILD`.')
        SubAssemblyLineItem.objects.create(subassembly=self.project, child_subassembly=other_child)
        SubAssemblyLineItem.objects.create(subassembly=child, child_subassembly=shared)
        SubAssemblyLineItem.objects.create(subassembly=other_child, child_subassembly=shared)
        SubAssemblyLineItem.objects.create(subassembly=self.project, child_subassembly=external_shared)
        SubAssemblyLineItem.objects.create(subassembly=external_shared, child_subassembly=external_child)
        for reference in ('PROJECT', 'CHILD', 'UNUSED'):
            SubAssembly.objects.create(reference=reference, name=reference, revision='1.0.0', team=target_team, project=target)
        url = reverse('bom:assembly_copy_into')

        def copy(references):
            return self.client.post(url, {
                'source_id': self.project.pk, 'target_parent_id': target.pk, 'references': json.dumps(references),
            })

        references = {}
        for assembly in (self.project, child, unused):
            response = copy(references)
            self.assertEqual(response.status_code, 409)
            self.assertEqual(response.json()['source_id'], assembly.pk)
            self.assertFalse(SubAssembly.objects.filter(project=target, original=self.project).exists())
            references[str(assembly.pk)] = f'{assembly.reference}-COPY'

        response = copy(references)
        self.assertEqual(response.status_code, 200)
        copied = SubAssembly.objects.get(pk=response.json()['id'])
        self.assertFalse(copied.is_toplevel)
        self.assertEqual(copied.project, target)
        self.assertEqual(copied.team, target_team)
        self.assertEqual(copied.instructions, 'Use `PROJECT-COPY` with `CHILD-COPY`.')
        self.assertTrue(SubAssemblyLineItem.objects.filter(subassembly=target, child_subassembly=copied).exists())
        copied_child = SubAssembly.objects.get(project=target, original=child)
        copied_branch = SubAssembly.objects.get(project=target, original=other_child)
        copied_shared = SubAssembly.objects.get(project=target, original=shared)
        copied_unused = SubAssembly.objects.get(project=target, original=unused)
        copied_external = SubAssembly.objects.get(project=target, original=external_shared)
        copied_external_child = SubAssembly.objects.get(project=target, original=external_child)
        self.assertEqual(copied_unused.reference, 'UNUSED-COPY')
        self.assertFalse(SubAssemblyLineItem.objects.filter(child_subassembly=copied_unused).exists())
        self.assertEqual(SubAssembly.objects.filter(project=target, original=shared).count(), 1)
        self.assertTrue(SubAssemblyLineItem.objects.filter(subassembly=copied_child, child_subassembly=copied_shared).exists())
        self.assertTrue(SubAssemblyLineItem.objects.filter(subassembly=copied_branch, child_subassembly=copied_shared).exists())
        self.assertTrue(SubAssemblyLineItem.objects.filter(
            subassembly=copied_external, child_subassembly=copied_external_child
        ).exists())
        self.assertTrue(SubAssemblyLineItem.objects.filter(
            subassembly=copied, child_subassembly=copied_child, notes='See `CHILD-COPY`.'
        ).exists())
        self.assertFalse(SubAssembly.objects.filter(project=target, original__isnull=False).exclude(team=target_team).exists())
        self.project.refresh_from_db()
        self.assertEqual(self.project.instructions, 'Use `PROJECT` with `CHILD`.')

    def test_copy_project_rejects_own_project_and_inaccessible_target(self):
        url = reverse('bom:assembly_copy_into')
        response = self.client.post(url, {'source_id': self.project.pk, 'target_parent_id': self.project.pk})
        self.assertEqual(response.status_code, 400)
        other_team = Team.objects.create(name='Inaccessible')
        inaccessible = SubAssembly.objects.create(
            reference='PRIVATE', name='Private', revision='1.0.0', team=other_team, is_toplevel=True
        )
        response = self.client.post(url, {'source_id': self.project.pk, 'target_parent_id': inaccessible.pk})
        self.assertEqual(response.status_code, 404)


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
        created = timezone.now()
        project = Assembly.objects.create(reference='PROJECT', name='Project', revision='1.0.0', team=team, created=created)
        Assembly.objects.filter(pk=project.pk).update(project=project, is_toplevel=True)
        first = Assembly.objects.create(
            reference='SAME', name='First', revision='1.0.0', team=team, project=project, created=created
        )
        second = Assembly.objects.create(
            reference='SAME', name='Second', revision='1.0.0', team=team, project=project,
            created=created - timedelta(days=1)
        )
        third = Assembly.objects.create(
            reference='SAME', name='Third', revision='1.0.0', team=team, project=project, created=created
        )
        Assembly.objects.create(reference='SAME-2', name='Existing', revision='1.0.0', team=team, project=project)
        older_child = Assembly.objects.create(
            reference='PROJECT', name='Duplicate', revision='1.0.0', team=team, project=project,
            created=created - timedelta(days=1)
        )
        try:
            executor = MigrationExecutor(connection)
            executor.migrate([self.migrate_to])
            self.assertEqual(SubAssembly.objects.get(pk=second.pk).reference, 'SAME')
            self.assertEqual(SubAssembly.objects.get(pk=first.pk).reference, 'SAME-3')
            self.assertEqual(SubAssembly.objects.get(pk=third.pk).reference, 'SAME-4')
            self.assertEqual(SubAssembly.objects.get(pk=older_child.pk).reference, 'PROJECT')
            self.assertEqual(SubAssembly.objects.get(pk=project.pk).reference, 'PROJECT-2')
        finally:
            MigrationExecutor(connection).migrate(MigrationExecutor(connection).loader.graph.leaf_nodes())


class ProjectReferenceMigrationTests(TransactionTestCase):
    def test_duplicate_roots_are_renamed_without_colliding_with_projects_or_children(self):
        migrate_from = ('bom', '0030_unique_assembly_reference_per_project')
        migrate_to = ('bom', '0031_unique_top_level_project_reference')
        executor = MigrationExecutor(connection)
        executor.migrate([migrate_from])
        old_apps = executor.loader.project_state([migrate_from]).apps
        Team = old_apps.get_model('bom', 'Team')
        Assembly = old_apps.get_model('bom', 'SubAssembly')
        team = Team.objects.create(name='Project migration test')
        created = timezone.now()
        first = Assembly.objects.create(
            reference='PROJECT', name='First', revision='1.0.0', team=team, is_toplevel=True, created=created
        )
        second = Assembly.objects.create(
            reference='PROJECT', name='Second', revision='1.0.0', team=team, is_toplevel=True,
            created=created - timedelta(days=1)
        )
        third = Assembly.objects.create(
            reference='PROJECT', name='Third', revision='1.0.0', team=team, is_toplevel=True, created=created
        )
        Assembly.objects.filter(pk=first.pk).update(project=first)
        Assembly.objects.filter(pk=second.pk).update(project=second)
        Assembly.objects.filter(pk=third.pk).update(project=third)
        Assembly.objects.create(reference='PROJECT-2', name='Existing', revision='1.0.0', team=team, is_toplevel=True)
        Assembly.objects.create(reference='PROJECT-3', name='Child', revision='1.0.0', team=team, project=first)
        Assembly.objects.create(reference='PROJECT-3', name='Child', revision='1.0.0', team=team, project=third)
        try:
            MigrationExecutor(connection).migrate([migrate_to])
            self.assertEqual(SubAssembly.objects.get(pk=second.pk).reference, 'PROJECT')
            self.assertEqual(SubAssembly.objects.get(pk=first.pk).reference, 'PROJECT-4')
            self.assertEqual(SubAssembly.objects.get(pk=third.pk).reference, 'PROJECT-5')
        finally:
            MigrationExecutor(connection).migrate(MigrationExecutor(connection).loader.graph.leaf_nodes())
