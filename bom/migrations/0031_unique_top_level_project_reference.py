from django.db import migrations, models
from django.db.models import Count


def rename_duplicate_projects(apps, schema_editor):
    Assembly = apps.get_model('bom', 'SubAssembly')
    assemblies = Assembly.objects.using(schema_editor.connection.alias)
    duplicates = (
        assemblies.filter(is_toplevel=True)
        .values('reference')
        .annotate(total=Count('pk'))
        .filter(total__gt=1)
    )
    for duplicate in list(duplicates):
        reference = duplicate['reference']
        projects = assemblies.filter(is_toplevel=True, reference=reference).order_by('created', 'pk')
        for project in list(projects)[1:]:
            suffix_number = 2
            while True:
                suffix = f'-{suffix_number}'
                candidate = f'{reference[:100 - len(suffix)]}{suffix}'
                if not assemblies.filter(is_toplevel=True, reference=candidate).exists() and not (
                    project.project_id and assemblies.filter(
                        project_id=project.project_id, reference=candidate
                    ).exclude(pk=project.pk).exists()
                ):
                    break
                suffix_number += 1
            assemblies.filter(pk=project.pk).update(reference=candidate)


class Migration(migrations.Migration):
    dependencies = [
        ('bom', '0030_unique_assembly_reference_per_project'),
    ]

    operations = [
        migrations.RunPython(rename_duplicate_projects, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name='subassembly',
            constraint=models.UniqueConstraint(
                fields=('reference',), condition=models.Q(is_toplevel=True),
                name='unique_top_level_project_reference',
            ),
        ),
    ]
