import uuid

import django.db.models.deletion
from django.db import migrations, models


def create_deleted_placeholder(apps, schema_editor):
    Team = apps.get_model('bom', 'Team')
    SubAssembly = apps.get_model('bom', 'SubAssembly')
    db = schema_editor.connection.alias
    team = Team.objects.using(db).create(name=f'Deleted subassembly placeholder {uuid.uuid4()}')
    SubAssembly.objects.using(db).create(
        team=team,
        reference='DELETED-SUBASSEMBLY',
        name='Deleted subassembly',
        revision='1.0.0',
        is_deleted_placeholder=True,
    )


def remove_deleted_placeholder(apps, schema_editor):
    SubAssembly = apps.get_model('bom', 'SubAssembly')
    db = schema_editor.connection.alias
    placeholder = SubAssembly.objects.using(db).filter(is_deleted_placeholder=True).first()
    if placeholder:
        SubAssembly.objects.using(db).filter(original=placeholder).update(original=None)
        team = placeholder.team
        placeholder.delete()
        team.delete()


class Migration(migrations.Migration):
    dependencies = [
        ('bom', '0028_subassembly_original_alter_subassembly_reference'),
    ]

    operations = [
        migrations.AddField(
            model_name='subassembly',
            name='original_deleted',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='subassembly',
            name='is_deleted_placeholder',
            field=models.BooleanField(default=False, editable=False),
        ),
        migrations.AddConstraint(
            model_name='subassembly',
            constraint=models.UniqueConstraint(
                condition=models.Q(is_deleted_placeholder=True),
                fields=('is_deleted_placeholder',),
                name='unique_deleted_subassembly_placeholder',
            ),
        ),
        migrations.AlterField(
            model_name='subassembly',
            name='project',
            field=models.ForeignKey(
                default=None, null=True, on_delete=django.db.models.deletion.CASCADE,
                related_name='children', to='bom.subassembly', verbose_name='Project',
            ),
        ),
        migrations.AlterField(
            model_name='subassembly',
            name='original',
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING,
                related_name='forks', to='bom.subassembly',
            ),
        ),
        migrations.RunPython(create_deleted_placeholder, remove_deleted_placeholder),
    ]
