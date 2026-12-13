from django.db.models import Q

from arches.app.models.models import ResourceInstance
from arches_abac_permissions.models import InclusionRule


class QuerySetRule(InclusionRule):
    """Rule whose definition describes a queryset filter."""

    @classmethod
    def get_search_rule_url(cls, inclusion_rule):
        # TODO: queryset rules have no search url equivalent yet.
        return False

    @classmethod
    def get_matching_resources(cls, inclusion_rule):
        return ResourceInstance.objects.filter(cls.get_resource_filter(inclusion_rule))

    @classmethod
    def get_resource_filter(cls, inclusion_rule):
        # TODO: queryset rules are not evaluated yet.
        return Q(pk__in=[])

    @classmethod
    def matches_resource(cls, inclusion_rule, resource):
        # TODO: queryset rules are not evaluated yet.
        return False

    class Meta:
        proxy = True
        app_label = "arches_abac_permissions"
