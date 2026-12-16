from django.db import migrations, models
from django.db.models import Count


def rename_duplicate_references(apps, schema_editor):
    Assembly = apps.get_model('bom', 'SubAssembly')
    assemblies = Assembly.objects.using(schema_editor.connection.alias)
    duplicates = (
        assemblies.filter(project__isnull=False)
        .values('project_id', 'reference')
        .annotate(total=Count('pk'))
        .filter(total__gt=1)
    )
    for duplicate in list(duplicates):
        project_id = duplicate['project_id']
        reference = duplicate['reference']
        matching = assemblies.filter(project_id=project_id, reference=reference).order_by('-is_toplevel', 'pk')
        for assembly in list(matching)[1:]:
            suffix_number = 2
            while True:
                suffix = f'-{suffix_number}'
                candidate = f'{reference[:100 - len(suffix)]}{suffix}'
                if not assemblies.filter(project_id=project_id, reference=candidate).exists():
                    break
                suffix_number += 1
            assemblies.filter(pk=assembly.pk).update(reference=candidate)


class Migration(migrations.Migration):
    dependencies = [
        ('bom', '0029_remix_deletion'),
    ]

    operations = [
        migrations.RunPython(rename_duplicate_references, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name='subassembly',
            constraint=models.UniqueConstraint(
                fields=('project', 'reference'), name='unique_assembly_reference_per_project',
            ),
        ),
    ]
