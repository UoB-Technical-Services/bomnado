from rest_framework import serializers

from bom import models


class PartSerializer(serializers.ModelSerializer):
    picture_url = serializers.SerializerMethodField()

    def get_picture_url(self, obj):
        return obj.picture_url

    class Meta:
        model = models.Part
        fields = (
            'url', 'reference', 'name', 'sale_code', 'hs_code', 'picture',
            'picture_url', 'dimensions', 'nature', 'manufacturer', 'spec', 'qc_steps',
            'created', 'updated', 'id', 'kgs', 'sources', 'end_of_life',
            'deprecated', 'review_notes'
        )


class PartSourceSerializer(serializers.ModelSerializer):
    class Meta:
        model = models.PartSource
        fields = '__all__'


class ProjectPKField(serializers.PrimaryKeyRelatedField):
    def get_queryset(self):
        user = self.context['request'].user
        return models.SubAssembly.objects.filter(is_toplevel=True, team__in=user.team_set.all())


class DealSerializer(serializers.ModelSerializer):
    project = ProjectPKField()

    class Meta:
        model = models.Deal
        fields = '__all__'


class DealLineItemSerializer(serializers.ModelSerializer):
    class Meta:
        model = models.DealLineItem
        fields = '__all__'


class SubAssemblySerializer(serializers.ModelSerializer):
    picture_url = serializers.SerializerMethodField()

    def validate_reference(self, value: str):
        if self.instance and self.instance.project_id and models.SubAssembly.objects.filter(
            project_id=self.instance.project_id, reference=value
        ).exclude(pk=self.instance.pk).exists():
            raise serializers.ValidationError('This reference is already used in this project.')
        return value

    def validate(self, attrs):
        attrs = super().validate(attrs)
        is_toplevel = attrs.get('is_toplevel', self.instance.is_toplevel if self.instance else False)
        reference = attrs.get('reference', self.instance.reference if self.instance else None)
        if is_toplevel and reference:
            projects = models.SubAssembly.objects.filter(is_toplevel=True, reference=reference)
            if self.instance:
                projects = projects.exclude(pk=self.instance.pk)
            if projects.exists():
                raise serializers.ValidationError({'reference': 'This reference is already used by another project.'})
        return attrs

    def get_picture_url(self, obj):
        return obj.picture_url

    class Meta:
        model = models.SubAssembly
        fields = (
            'reference', 'name', 'revision', 'picture', 'picture_url',
            'sale_code', 'hs_code', 'is_toplevel', 'created', 'updated',
            'id', 'url', 'deprecated', 'spec', 'qc_steps', 'instructions',
            'production_phase', 'team', 'review_notes'
        )


class SubAssemblyLineItemSerializer(serializers.ModelSerializer):
    class Meta:
        model = models.SubAssemblyLineItem
        fields = ('id', 'subassembly', 'child_part', 'child_subassembly', 'quantity', 'notes')
