"""
ARCHES - a program developed to inventory and manage immovable cultural heritage.
Copyright (C) 2013 J. Paul Getty Trust and World Monuments Fund
This program is free software: you can redistribute it and/or modify
it under the terms of the GNU Affero General Public License as
published by the Free Software Foundation, either version 3 of the
License, or (at your option) any later version.
This program is distributed in the hope that it will be useful,
but WITHOUT ANY WARRANTY; without even the implied warranty of
MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
GNU Affero General Public License for more details.
You should have received a copy of the GNU Affero General Public License
along with this program. If not, see <http://www.gnu.org/licenses/>.
"""

from __future__ import annotations

import logging

from django.contrib.auth.models import Group, User
from django.core.exceptions import FieldDoesNotExist
from django.db import DatabaseError
from django.db.models import Exists, OuterRef, Q

from arches.app.models.models import ResourceInstance
from arches.app.models.system_settings import settings
from arches.app.permissions.arches_default_deny import (
    ArchesDefaultDenyPermissionFramework,
)
from arches.app.search.elasticsearch_dsl_builder import Bool
from arches.app.search.search import SearchEngine

logger = logging.getLogger(__name__)


class ArchesAbacPermissionFramework(ArchesDefaultDenyPermissionFramework):
    """
    Attribute-based access control (ABAC) permission framework.

    This starts from Arches' default-deny behavior: a user or group has no
    access to a resource instance unless permission is explicitly granted.
    Permissions granted to a group by an InclusionRule apply to any resource
    instance the rule matches. They are added in ``get_perms``, which drives
    the single-resource checks (``user_can_read_resource``,
    ``user_can_edit_resource``, ``user_can_delete_resource``,
    ``has_group_perm``), in ``get_permitted_resourceinstance_ids``, which drives
    ``filter_resource_queryset`` and so SQL-based search such as arches-search,
    and in ``get_filtered_instances``
    (read access only), which drives map tiles, related resources and the geo
    and resource listing APIs. Elasticsearch results are not yet filtered by
    rules.
    """

    def __init__(self):
        super().__init__()
        self.reported_failures = set()

    def get_groups(self, user_or_group: User | Group | None):
        if isinstance(user_or_group, Group):
            return [user_or_group]
        if isinstance(user_or_group, User):
            return user_or_group.groups.all()
        return Group.objects.none()

    def evaluate_rule(self, rule, evaluate, default):
        """Run evaluate(rule), treating a rule that raises as matching nothing."""
        try:
            return evaluate(rule)
        except DatabaseError:
            raise
        except Exception as e:
            # The framework lives for the whole process and a broken rule fails
            # on every check, so log the trace once per rule and kind of error.
            failure = (rule.pk, type(e))
            log = (
                logger.warning
                if failure in self.reported_failures
                else logger.exception
            )
            self.reported_failures.add(failure)
            log(
                "Inclusion rule %s (%s) could not be evaluated and is being "
                "treated as matching nothing.",
                rule.pk,
                rule.name,
            )
            return default

    def get_abac_perms(
        self, user_or_group: User | Group | None, obj: ResourceInstance
    ) -> set[str]:
        """
        Return the permission codenames that ``user_or_group`` is granted on
        ``obj`` by the inclusion rules assigned to its groups.
        """
        from arches_abac_permissions.models import InclusionRuleGroupPermission

        grants = (
            InclusionRuleGroupPermission.objects.filter(
                group__in=self.get_groups(user_or_group), rule__active=True
            )
            .select_related("rule")
            .prefetch_related("permissions")
        )
        perms = set()
        for grant in grants:
            codenames = {permission.codename for permission in grant.permissions.all()}
            # Skip evaluating a rule that would grant nothing new.
            if codenames - perms and self.evaluate_rule(
                grant.rule, lambda r: r.matches_resource(obj), default=False
            ):
                perms |= codenames
        return perms

    def get_granted_rules(self, user: User, permission: str):
        """
        Return the active inclusion rules that grant ``permission`` (a
        codename, optionally prefixed "app_label.") to any of ``user``'s groups.
        """
        from arches_abac_permissions.models import InclusionRule

        app_label, _, codename = permission.rpartition(".")
        grant_filter = Q(
            active=True,
            group_permissions__group__in=self.get_groups(user),
            group_permissions__permissions__codename=codename,
        )
        if app_label:
            grant_filter &= Q(
                group_permissions__permissions__content_type__app_label=app_label
            )
        return InclusionRule.objects.filter(grant_filter).distinct()

    def get_abac_rule_matches(self, user: User, permission: str):
        """
        Return one single-column queryset per inclusion rule, of the ids of the
        resource instances it matches, for the rules that grant ``user``'s
        groups ``permission``.
        """
        return self._rule_matches(self.get_granted_rules(user, permission))

    def _rule_matches(self, rules):
        rule_matches = []
        for rule in rules:
            matching = self.evaluate_rule(
                rule, lambda r: r.get_matching_resource_ids_for_rule(), default=None
            )
            if matching is not None:
                rule_matches.append(matching)
        return rule_matches

    def get_abac_resources(self, user: User, permission: str):
        """
        Return the resource instances on which ``user`` is granted
        ``permission`` by the inclusion rules assigned to its groups.
        """
        matches = Q()
        for matching_ids in self.get_abac_rule_matches(user, permission):
            matches |= Q(pk__in=matching_ids)
        if not matches:
            return ResourceInstance.objects.none()
        return ResourceInstance.objects.filter(matches)

    def get_permitted_resourceinstance_ids(
        self,
        user: User,
        permission: str = "models.view_resourceinstance",
    ):
        permitted = super().get_permitted_resourceinstance_ids(user, permission)
        if user.is_superuser:
            return permitted
        return self._union_rule_matches(
            permitted, self.get_granted_rules(user, permission)
        )

    def _union_rule_matches(self, permitted, rules):
        rule_matches = self._rule_matches(rules)
        if not rule_matches:
            return permitted
        return permitted.union(*rule_matches, all=False)

    def filter_resource_queryset(
        self,
        user: User,
        queryset,
        resourceinstance_field: str = "resourceinstanceid",
        permission: str = "models.view_resourceinstance",
    ):
        """
        When every rule granting ``user`` ``permission`` can say which
        resources it matches from the resource's own columns, filter on those
        columns directly instead of collecting every matching id first.
        Otherwise filter on the permitted ids, as the default-deny framework
        does.
        """
        if user.is_superuser:
            return queryset

        rules = list(self.get_granted_rules(user, permission))
        resource_filters = [
            self.evaluate_rule(
                rule, lambda r: r.get_resource_filter_for_rule(), default=None
            )
            for rule in rules
        ]
        if (
            not resource_filters
            or None in resource_filters
            or not self._references_resource(queryset.model, resourceinstance_field)
        ):
            permitted = self._union_rule_matches(
                super().get_permitted_resourceinstance_ids(user, permission), rules
            )
            return queryset.filter(**{f"{resourceinstance_field}__in": permitted})

        visible = Q(pk__in=self.get_granted_resourceinstance_ids(user, permission)) | Q(
            principaluser_id=user.id
        )
        for resource_filter in resource_filters:
            visible |= resource_filter
        if issubclass(queryset.model, ResourceInstance):
            return queryset.filter(visible)
        return queryset.filter(
            Exists(
                ResourceInstance.objects.filter(
                    visible, pk=OuterRef(resourceinstance_field)
                )
            )
        )

    @staticmethod
    def _references_resource(model, resourceinstance_field):
        if issubclass(model, ResourceInstance):
            return resourceinstance_field in ("pk", "resourceinstanceid")
        try:
            field = model._meta.get_field(resourceinstance_field)
        except FieldDoesNotExist:
            return False
        return field.is_relation and issubclass(field.related_model, ResourceInstance)

    def get_filtered_instances(
        self,
        user: User,
        search_engine: SearchEngine | None = None,
        allresources: bool = False,
        resources: list[str] | None = None,
    ):
        """
        Return (is_exclusive, resource ids) as the default-deny framework does,
        adding the resources that inclusion rules let ``user`` read. When
        ``resources`` is given, only rule matches among them are added.
        Without Elasticsearch, the default-deny database fallback already
        includes them through ``get_permitted_resourceinstance_ids``.
        """
        is_exclusive, instances = super().get_filtered_instances(
            user, search_engine, allresources, resources
        )
        if user.is_superuser or not is_exclusive or not settings.ELASTICSEARCH_ENABLED:
            return is_exclusive, instances

        abac_permitted = self.get_abac_resources(user, "models.view_resourceinstance")
        if resources is not None:
            abac_permitted = abac_permitted.filter(resourceinstanceid__in=resources)
        abac_ids = [str(pk) for pk in abac_permitted.values_list("pk", flat=True)]
        # dict.fromkeys de-duplicates while keeping the framework's order.
        return is_exclusive, list(
            dict.fromkeys([str(pk) for pk in instances] + abac_ids)
        )

    def get_permission_search_filter(self, user: User) -> Bool:
        # TODO: OR in an ABAC-derived search filter once rule evaluation
        # exists.
        return super().get_permission_search_filter(user)

    def get_perms(
        self, user_or_group: User | Group, obj: ResourceInstance
    ) -> list[str]:
        perms = super().get_perms(user_or_group, obj)
        abac_perms = self.get_abac_perms(user_or_group, obj)
        return perms + sorted(abac_perms.difference(perms))
