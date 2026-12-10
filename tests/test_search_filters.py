import json
from unittest import mock

from django.contrib.auth.models import Group, Permission, User

from arches.app.search.elasticsearch_dsl_builder import Bool, Nested, Term
from arches_abac_permissions.models import InclusionRuleGroupPermission
from arches_abac_permissions.permissions.arches_abac_permission_framework import (
    ArchesAbacPermissionFramework,
)
from arches_abac_permissions.rules.lifecycle_state_rule import LifecycleStateRule
from tests.test_inclusion_rules import (
    LifecycleTestCase,
    make_rule,
    elasticsearch_filter_raising,
)

FRAMEWORK_LOGGER = (
    "arches_abac_permissions.permissions.arches_abac_permission_framework"
)


def dsl(search_filter):
    return json.loads(json.dumps(search_filter.dsl))


def lifecycle_filter(inclusion_rule):
    """Stands in for a rule's Elasticsearch filter."""
    state = inclusion_rule.definition["lifecycle_state_id"]
    return Term(field="resource_instance_lifecycle_state_id", term=state)


class PermissionSearchFilterTests(LifecycleTestCase):
    def setUp(self):
        self.framework = ArchesAbacPermissionFramework()
        self.group = Group.objects.create(name="searchers")
        self.user = User.objects.create(username="searcher")
        self.user.groups.add(self.group)
        patch = mock.patch.object(
            LifecycleStateRule, "get_elasticsearch_filter", side_effect=lifecycle_filter
        )
        patch.start()
        self.addCleanup(patch.stop)

    def grant(self, rule, codename="view_resourceinstance"):
        grant = InclusionRuleGroupPermission.objects.create(rule=rule, group=self.group)
        grant.permissions.set(Permission.objects.filter(codename=codename))

    def rule_clauses(self):
        should = dsl(self.framework.get_permission_search_filter(self.user))["bool"][
            "filter"
        ][0]["bool"]["should"]
        # The first clause is the default-deny filter.
        return should[1:]

    def test_rules_without_a_filter_have_none(self):
        rule = make_rule(
            modulename="tile_node_value_rule.py",
            classname="TileNodeValueRule",
            definition={},
        )
        self.assertIsNone(rule.get_elasticsearch_filter_for_rule())

    def test_adds_filters_of_rules_granting_read(self):
        active = self.make_lifecycle_rule()
        self.grant(active)
        self.assertEqual(
            self.rule_clauses(), [dsl(active.get_elasticsearch_filter_for_rule())]
        )

    def test_ignores_other_grants_and_rules(self):
        self.grant(self.make_lifecycle_rule(), codename="change_resourceinstance")
        inactive = self.make_lifecycle_rule(state=self.draft_state)
        inactive.active = False
        inactive.save()
        self.grant(inactive)
        self.grant(
            make_rule(
                modulename="tile_node_value_rule.py", classname="TileNodeValueRule"
            )
        )
        other_group = Group.objects.create(name="others")
        InclusionRuleGroupPermission.objects.create(
            rule=self.make_lifecycle_rule(), group=other_group
        ).permissions.set(Permission.objects.filter(codename="view_resourceinstance"))
        self.assertEqual(self.rule_clauses(), [])

    def test_skips_an_empty_filter(self):
        self.grant(self.make_lifecycle_rule())
        with mock.patch.object(
            LifecycleStateRule, "get_elasticsearch_filter", return_value=Bool()
        ):
            self.assertEqual(self.rule_clauses(), [])

    def test_knowing_a_rule_has_a_filter_does_not_build_it(self):
        rule = self.make_lifecycle_rule()
        self.assertFalse(
            make_rule(
                modulename="tile_node_value_rule.py", classname="TileNodeValueRule"
            ).has_elasticsearch_filter_for_rule()
        )
        with mock.patch.object(
            LifecycleStateRule,
            "get_elasticsearch_filter",
            elasticsearch_filter_raising(AssertionError("built the filter")),
        ):
            self.assertTrue(rule.has_elasticsearch_filter_for_rule())

    def test_skips_a_filter_that_restricts_nothing_however_wrapped(self):
        self.grant(self.make_lifecycle_rule())
        state = Term(field="resource_instance_lifecycle_state_id", term="x")
        for label, search_filter in (
            ("filter of empty", Bool().filter(Bool())),
            ("should of empty", Bool().should(Bool())),
            ("nested empty", Nested(path="geometries", query=Bool())),
            ("should with an empty option", Bool().should(state).should(Bool())),
        ):
            with (
                self.subTest(label),
                mock.patch.object(
                    LifecycleStateRule,
                    "get_elasticsearch_filter",
                    return_value=search_filter,
                ),
            ):
                self.assertEqual(self.rule_clauses(), [])
        for label, search_filter in (
            ("filter with an empty part", Bool().filter(state).filter(Bool())),
            ("excludes something", Bool().must_not(state)),
        ):
            with (
                self.subTest(label),
                mock.patch.object(
                    LifecycleStateRule,
                    "get_elasticsearch_filter",
                    return_value=search_filter,
                ),
            ):
                self.assertEqual(self.rule_clauses(), [dsl(search_filter)])

    def test_skips_a_filter_that_is_not_a_query(self):
        self.grant(self.make_lifecycle_rule())
        with (
            mock.patch.object(
                LifecycleStateRule,
                "get_elasticsearch_filter",
                return_value={"term": {}},
            ),
            self.assertLogs(FRAMEWORK_LOGGER),
        ):
            self.assertEqual(self.rule_clauses(), [])

    def test_skips_a_broken_rule(self):
        broken = self.make_lifecycle_rule()
        broken.definition = {}
        broken.save()
        self.grant(broken)
        with self.assertLogs(FRAMEWORK_LOGGER):
            self.assertEqual(self.rule_clauses(), [])
