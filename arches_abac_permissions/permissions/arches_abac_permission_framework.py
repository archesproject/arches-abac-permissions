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
from django.db import DatabaseError
from django.db.models import Q

from arches.app.models.models import ResourceInstance
from arches.app.models.system_settings import settings
from arches.app.permissions.arches_default_deny import (
    ArchesDefaultDenyPermissionFramework,
)
from arches.app.search.elasticsearch_dsl_builder import Bool, Query
from arches.app.search.mappings import RESOURCES_INDEX
from arches.app.search.search import SearchEngine
from arches.app.search.search_engine_factory import SearchEngineFactory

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
    in ``get_filtered_instances``
    (read access only), which drives map tiles, related resources and the geo
    and resource listing APIs, and in ``get_permission_search_filter``, which
    drives Elasticsearch search for the rules that can be expressed there (see
    ``InclusionRule.get_elasticsearch_filter``).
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

        grants = list(
            InclusionRuleGroupPermission.objects.filter(
                group__in=self.get_groups(user_or_group), rule__active=True
            )
            .select_related("rule")
            .prefetch_related("permissions")
        )
        es_evaluated = [
            grant.rule
            for grant in grants
            if self.evaluate_rule(
                grant.rule,
                lambda r: getattr(r.get_class_module(), "evaluated_in_es", False),
                default=False,
            )
        ]
        matched_in_es = self.get_rules_matching_in_es(es_evaluated, obj)
        perms = set()
        for grant in grants:
            codenames = {permission.codename for permission in grant.permissions.all()}
            # Skip evaluating a rule that would grant nothing new.
            if not codenames - perms:
                continue
            if matched_in_es is not None and grant.rule in es_evaluated:
                matches = str(grant.rule.pk) in matched_in_es
            else:
                matches = self.evaluate_rule(
                    grant.rule, lambda r: r.matches_resource(obj), default=False
                )
            if matches:
                perms |= codenames
        return perms

    def get_rules_matching_in_es(self, rules, obj: ResourceInstance) -> set[str] | None:
        """
        Return the ids of the ``rules`` that match ``obj`` in the search index,
        in one request: each rule's filter is a named query. None when the
        request fails, so the rules are checked one at a time instead.
        """
        named = []
        for rule in rules:
            search_filter = self.evaluate_rule(
                rule, lambda r: r.get_elasticsearch_filter_for_rule(), default=None
            )
            if search_filter is not None:
                named.append(
                    {"bool": {"filter": [search_filter.dsl], "_name": str(rule.pk)}}
                )
        if not named:
            return set()
        query = Query(SearchEngineFactory().create(), start=0, limit=1)
        query.add_query(
            {
                "bool": {
                    "filter": [{"ids": {"values": [str(obj.pk)]}}],
                    "should": named,
                    "minimum_should_match": 1,
                }
            }
        )
        try:
            hits = query.search(index=RESOURCES_INDEX)["hits"]["hits"]
        except Exception:
            logger.warning("Search rules could not be checked together for %s.", obj.pk)
            return None
        return set(hits[0].get("matched_queries", [])) if hits else set()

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
        Return one queryset per inclusion rule, of the resource instances it
        matches, for the rules that grant ``user``'s groups ``permission``.
        """
        rule_matches = []
        for rule in self.get_granted_rules(user, permission):
            matching = self.evaluate_rule(
                rule, lambda r: r.get_matching_resources(), default=None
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
        for matching in self.get_abac_rule_matches(user, permission):
            matches |= Q(pk__in=matching.values("pk"))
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
        rule_matches = [
            matching.values("resourceinstanceid")
            for matching in self.get_abac_rule_matches(user, permission)
        ]
        if not rule_matches:
            return permitted
        return permitted.union(*rule_matches, all=True)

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
        has_access = Bool().should(super().get_permission_search_filter(user))
        for rule in self.get_granted_rules(user, "models.view_resourceinstance"):
            search_filter = self.evaluate_rule(
                rule, restricting_elasticsearch_filter, default=None
            )
            if search_filter is not None:
                has_access.should(search_filter)
        return Bool().filter(has_access)

    def get_perms(
        self, user_or_group: User | Group, obj: ResourceInstance
    ) -> list[str]:
        perms = super().get_perms(user_or_group, obj)
        abac_perms = self.get_abac_perms(user_or_group, obj)
        return perms + sorted(abac_perms.difference(perms))


def restricting_elasticsearch_filter(rule):
    """The rule's Elasticsearch filter, or None when it has none or restricts nothing."""
    search_filter = rule.get_elasticsearch_filter_for_rule()
    if search_filter is None or not has_elasticsearch_clauses(search_filter):
        return None
    return search_filter


def has_elasticsearch_clauses(search_filter):
    """Whether the filter restricts anything: Elasticsearch matches every document for an empty bool, however deeply it is wrapped."""
    return not matches_everything_in_elasticsearch_doc(search_filter.dsl)


def matches_everything_in_elasticsearch_doc(dsl):
    """Whether Elasticsearch would return every document for this query."""
    if "match_all" in dsl:
        return True
    if "nested" in dsl:
        return matches_everything_in_elasticsearch_doc(dsl["nested"]["query"])
    if "bool" not in dsl:
        return False
    clauses = dsl["bool"]
    if clauses.get("must_not"):
        return False
    required = clauses.get("filter", []) + clauses.get("must", [])
    if not all(matches_everything_in_elasticsearch_doc(clause) for clause in required):
        return False
    should = clauses.get("should", [])
    # Without other clauses, or with a minimum set, one should clause must match.
    if should and (not required or clauses.get("minimum_should_match")):
        return any(matches_everything_in_elasticsearch_doc(clause) for clause in should)
    return True
