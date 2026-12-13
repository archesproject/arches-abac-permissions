import uuid
from unittest import mock

from django.contrib.auth.models import Group, Permission, User
from django.core.exceptions import ValidationError
from django.db import DatabaseError, IntegrityError, transaction
from django.test import TestCase

from arches.app.models.models import (
    GraphModel,
    Node,
    NodeGroup,
    ResourceInstance,
    ResourceInstanceLifecycle,
    ResourceInstanceLifecycleState,
    TileModel,
)
from arches.app.permissions.arches_default_deny import (
    settings as default_deny_settings,
)
from arches.app.search.search_engine_factory import SearchEngineInstance
from arches_abac_permissions.models import InclusionRule, InclusionRuleGroupPermission
from arches_abac_permissions.permissions.arches_abac_permission_framework import (
    ArchesAbacPermissionFramework,
)
from arches_abac_permissions.rules.lifecycle_state_rule import LifecycleStateRule
from arches_abac_permissions.rules.queryset_rule import QuerySetRule
from arches_abac_permissions.rules.search_rule import SearchRule


def make_rule(name="rule", **kwargs):
    kwargs.setdefault("definition", {})
    return InclusionRule.objects.create(name=name, **kwargs)


class InclusionRuleTests(TestCase):
    def test_defaults(self):
        rule = make_rule()
        self.assertIsInstance(rule.inclusionruleid, uuid.UUID)
        self.assertIsNotNone(rule.created)
        self.assertIsNone(rule.owner)
        self.assertEqual(InclusionRule._meta.db_table, "inclusion_rules")

    def test_owner_set_null_on_delete(self):
        user = User.objects.create(username="owner")
        rule = make_rule(owner=user)
        user.delete()
        rule.refresh_from_db()
        self.assertIsNone(rule.owner)

    def test_get_class_module(self):
        search = make_rule(
            modulename="search_rule.py", classname="SearchRule", definition={}
        )
        queryset = make_rule(
            modulename="queryset_rule.py", classname="QuerySetRule", definition={}
        )
        self.assertIs(search.get_class_module(), SearchRule)
        self.assertIs(queryset.get_class_module(), QuerySetRule)

    def test_search_rule_url(self):
        rule = make_rule(
            modulename="search_rule.py",
            classname="SearchRule",
            definition={"paging-filter": 1, "term-filter": [{"inverted": False}]},
        )
        url = rule.get_search_rule_url()
        self.assertTrue(url.startswith("/search?"))
        self.assertIn("paging-filter=1", url)
        self.assertIn("term-filter=%5B%7B%22inverted%22%3A%20false%7D%5D", url)

    def test_queryset_rule_url_is_false(self):
        rule = make_rule(modulename="queryset_rule.py", classname="QuerySetRule")
        self.assertIs(rule.get_search_rule_url(), False)


class LifecycleTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        lifecycle = ResourceInstanceLifecycle.objects.create(name="Test lifecycle")
        cls.draft_state = cls.make_state(lifecycle, "Draft", is_initial_state=True)
        cls.active_state = cls.make_state(lifecycle, "Active")
        other_lifecycle = ResourceInstanceLifecycle.objects.create(name="Other")
        cls.other_lifecycle_state = cls.make_state(
            other_lifecycle, "Other initial", is_initial_state=True
        )

        cls.graph = cls.make_graph("test_graph", lifecycle)
        cls.other_graph = cls.make_graph("other_graph", lifecycle)
        cls.branch = GraphModel.objects.create(
            name="Branch", slug="branch", isresource=False
        )
        cls.nodegroup = NodeGroup.objects.create()
        Node.objects.create(
            name="Name",
            datatype="string",
            graph=cls.graph,
            nodegroup=cls.nodegroup,
            istopnode=False,
        )

        cls.matching = cls.make_resource(cls.graph, cls.active_state)
        cls.also_matching = cls.make_resource(cls.graph, cls.active_state)
        cls.non_matching = cls.make_resource(cls.graph, cls.draft_state)
        cls.other_graph_active = cls.make_resource(cls.other_graph, cls.active_state)

    @staticmethod
    def make_state(lifecycle, name, is_initial_state=False):
        return ResourceInstanceLifecycleState.objects.create(
            name=name,
            action_label=name,
            resource_instance_lifecycle=lifecycle,
            is_initial_state=is_initial_state,
        )

    @staticmethod
    def make_graph(slug, lifecycle):
        return GraphModel.objects.create(
            name=slug,
            slug=slug,
            isresource=True,
            resource_instance_lifecycle=lifecycle,
        )

    @classmethod
    def make_resource(cls, graph, state):
        resource = ResourceInstance.objects.create(
            graph=graph, resource_instance_lifecycle_state=state
        )
        TileModel.objects.create(
            resourceinstance=resource, nodegroup=cls.nodegroup, data={}, sortorder=0
        )
        return resource

    def make_lifecycle_rule(self, state=None, graph=None):
        return make_rule(
            modulename="lifecycle_state_rule.py",
            classname="LifecycleStateRule",
            definition={
                "graphid": str((graph or self.graph).pk),
                "lifecycle_state_id": str((state or self.active_state).pk),
            },
        )


class LifecycleStateRuleTests(LifecycleTestCase):
    def matching_resources(self, rule):
        return set(rule.get_class_module().get_matching_resources(rule))

    def test_get_class_module(self):
        rule = self.make_lifecycle_rule()
        self.assertIs(rule.get_class_module(), LifecycleStateRule)

    def test_matches_graph_and_state(self):
        self.assertEqual(
            self.matching_resources(self.make_lifecycle_rule()),
            {self.matching, self.also_matching},
        )
        self.assertEqual(
            self.matching_resources(self.make_lifecycle_rule(self.draft_state)),
            {self.non_matching},
        )
        self.assertEqual(
            self.matching_resources(self.make_lifecycle_rule(graph=self.other_graph)),
            {self.other_graph_active},
        )

    def test_matches_resource(self):
        rule = self.make_lifecycle_rule()
        self.assertTrue(LifecycleStateRule.matches_resource(rule, self.matching))
        self.assertFalse(LifecycleStateRule.matches_resource(rule, self.non_matching))
        self.assertFalse(
            LifecycleStateRule.matches_resource(rule, self.other_graph_active)
        )

    def test_search_rule_url(self):
        url = self.make_lifecycle_rule().get_search_rule_url()
        self.assertTrue(url.startswith("/search?"))
        self.assertIn(f"%22graphid%22%3A%20%22{self.graph.pk}%22", url)
        self.assertIn(f"%22id%22%3A%20%22{self.active_state.pk}%22", url)

    def test_evaluation_needs_no_queries(self):
        rule = self.make_lifecycle_rule()
        with self.assertNumQueries(0):
            self.assertTrue(rule.matches_resource(self.matching))
            self.assertFalse(rule.matches_resource(self.non_matching))
            rule.get_matching_resources()
            rule.get_search_rule_url()

    def test_invalid_ids_match_nothing(self):
        for definition in (
            {},
            {"graphid": "nope", "lifecycle_state_id": str(self.active_state.pk)},
            {"graphid": str(self.graph.pk), "lifecycle_state_id": None},
            {"graphid": str(self.graph.pk), "lifecycle_state_id": 5},
        ):
            with self.subTest(definition=definition):
                rule = self.make_lifecycle_rule()
                rule.definition = definition
                self.assertFalse(rule.matches_resource(self.matching))
                self.assertEqual(list(rule.get_matching_resources()), [])
                self.assertIs(rule.get_search_rule_url(), False)

    def test_invalid_definitions(self):
        graphid = str(self.graph.pk)
        stateid = str(self.active_state.pk)
        for definition in (
            {},
            {"graphid": graphid},
            {"lifecycle_state_id": stateid},
            {"graphid": str(uuid.uuid4()), "lifecycle_state_id": stateid},
            {"graphid": "not-a-uuid", "lifecycle_state_id": stateid},
            {"graphid": str(self.branch.pk), "lifecycle_state_id": stateid},
            {"graphid": graphid, "lifecycle_state_id": str(uuid.uuid4())},
            {"graphid": graphid, "lifecycle_state_id": "not-a-uuid"},
            {
                "graphid": graphid,
                "lifecycle_state_id": str(self.other_lifecycle_state.pk),
            },
        ):
            with self.subTest(definition=definition):
                rule = make_rule(
                    modulename="lifecycle_state_rule.py",
                    classname="LifecycleStateRule",
                    definition=definition,
                )
                with self.assertRaises(ValidationError):
                    LifecycleStateRule.validate_definition(rule)


class InclusionRuleGroupPermissionTests(TestCase):
    def setUp(self):
        self.rule = make_rule()
        self.group = Group.objects.create(name="g")

    def test_unique_rule_group(self):
        InclusionRuleGroupPermission.objects.create(rule=self.rule, group=self.group)
        with self.assertRaises(IntegrityError), transaction.atomic():
            InclusionRuleGroupPermission.objects.create(
                rule=self.rule, group=self.group
            )

    def test_permissions_m2m(self):
        perm = Permission.objects.get(codename="view_resourceinstance")
        grant = InclusionRuleGroupPermission.objects.create(
            rule=self.rule, group=self.group
        )
        grant.permissions.add(perm)
        self.assertEqual(list(grant.permissions.all()), [perm])
        self.assertEqual(list(self.rule.group_permissions.all()), [grant])


class AbacRuleEvaluationTests(LifecycleTestCase):
    def setUp(self):
        self.framework = ArchesAbacPermissionFramework()
        self.group = Group.objects.create(name="Active readers")
        self.user = User.objects.create(username="reader")
        self.user.groups.add(self.group)
        self.user.user_permissions.add(
            Permission.objects.get(codename="read_nodegroup")
        )
        self.grant(self.make_lifecycle_rule(), "view_resourceinstance")

    def grant(self, rule, *codenames, group=None):
        grant = InclusionRuleGroupPermission.objects.create(
            rule=rule, group=group or self.group
        )
        grant.permissions.set(Permission.objects.filter(codename__in=codenames))

    def test_get_perms_includes_rule_perms_for_matching_resource(self):
        self.assertIn(
            "view_resourceinstance", self.framework.get_perms(self.group, self.matching)
        )
        self.assertIn(
            "view_resourceinstance", self.framework.get_perms(self.user, self.matching)
        )

    def test_get_perms_excludes_rule_perms_for_non_matching_resource(self):
        self.assertNotIn(
            "view_resourceinstance",
            self.framework.get_perms(self.user, self.non_matching),
        )

    def test_only_granted_perms_are_added(self):
        self.assertNotIn(
            "change_resourceinstance",
            self.framework.get_perms(self.user, self.matching),
        )

    def test_rules_of_other_groups_do_not_apply(self):
        other_group = Group.objects.create(name="Active editors")
        self.grant(
            self.make_lifecycle_rule(),
            "change_resourceinstance",
            group=other_group,
        )
        self.assertNotIn(
            "change_resourceinstance",
            self.framework.get_perms(self.user, self.matching),
        )

    def test_inactive_rules_grant_nothing(self):
        InclusionRule.objects.update(active=False)
        self.assertNotIn(
            "view_resourceinstance", self.framework.get_perms(self.user, self.matching)
        )
        self.assertFalse(
            self.framework.get_abac_resources(
                self.user, "models.view_resourceinstance"
            ).exists()
        )

    def test_has_group_perm(self):
        self.assertTrue(
            self.framework.has_group_perm(
                self.group, "view_resourceinstance", self.matching
            )
        )
        self.assertFalse(
            self.framework.has_group_perm(
                self.group, "view_resourceinstance", self.non_matching
            )
        )

    def test_user_can_read_resource(self):
        self.assertTrue(
            self.framework.user_can_read_resource(self.user, resource=self.matching)
        )
        self.assertFalse(
            self.framework.user_can_read_resource(self.user, resource=self.non_matching)
        )
        self.assertFalse(
            self.framework.user_can_edit_resource(self.user, resource=self.matching)
        )

    def test_filter_resource_queryset_includes_rule_matches(self):
        filtered = self.framework.filter_resource_queryset(
            self.user, ResourceInstance.objects.filter(graph=self.graph)
        )
        self.assertEqual(set(filtered), {self.matching, self.also_matching})

    def test_filter_resource_queryset_by_other_field(self):
        filtered = self.framework.filter_resource_queryset(
            self.user,
            TileModel.objects.filter(nodegroup=self.nodegroup),
            resourceinstance_field="resourceinstance_id",
        )
        self.assertEqual(
            {tile.resourceinstance_id for tile in filtered},
            {self.matching.pk, self.also_matching.pk},
        )

    def test_filter_resource_queryset_only_granted_permission(self):
        filtered = self.framework.filter_resource_queryset(
            self.user,
            ResourceInstance.objects.filter(graph=self.graph),
            permission="models.change_resourceinstance",
        )
        self.assertFalse(filtered.exists())

    def test_filter_resource_queryset_keeps_explicit_grants(self):
        self.framework.assign_perm(
            "view_resourceinstance", self.group, self.non_matching
        )
        filtered = self.framework.filter_resource_queryset(
            self.user, ResourceInstance.objects.filter(graph=self.graph)
        )
        self.assertEqual(
            set(filtered), {self.matching, self.also_matching, self.non_matching}
        )

    def test_filter_resource_queryset_keeps_owned_resources(self):
        ResourceInstance.objects.filter(pk=self.non_matching.pk).update(
            principaluser=self.user
        )
        filtered = self.framework.filter_resource_queryset(
            self.user, ResourceInstance.objects.filter(graph=self.graph)
        )
        self.assertEqual(
            set(filtered), {self.matching, self.also_matching, self.non_matching}
        )

    def test_get_permitted_resourceinstance_ids_superuser_gets_every_resource_once(
        self,
    ):
        superuser = User.objects.create(username="rules superuser", is_superuser=True)
        superuser.groups.add(self.group)
        permitted = self.framework.get_permitted_resourceinstance_ids(superuser)
        self.assertCountEqual(
            [row["resourceinstanceid"] for row in permitted],
            ResourceInstance.objects.values_list("pk", flat=True),
        )

    def test_filter_resource_queryset_ignores_unevaluated_rules(self):
        self.grant(
            make_rule(modulename="search_rule.py", classname="SearchRule"),
            "view_resourceinstance",
        )
        filtered = self.framework.filter_resource_queryset(
            self.user, ResourceInstance.objects.filter(graph=self.graph)
        )
        self.assertEqual(set(filtered), {self.matching, self.also_matching})

    def filtered_instance_ids(self, user=None, resources=None):
        # The default-deny part comes from the database rather than an
        # Elasticsearch index the test resources were never added to.
        with mock.patch.object(default_deny_settings, "ELASTICSEARCH_ENABLED", False):
            is_exclusive, instances = self.framework.get_filtered_instances(
                user or self.user, resources=resources
            )
        self.assertTrue(is_exclusive)
        return set(instances)

    def test_get_filtered_instances_includes_rule_matches(self):
        self.assertEqual(
            self.filtered_instance_ids(),
            {str(self.matching.pk), str(self.also_matching.pk)},
        )

    def test_get_filtered_instances_limits_rule_matches_to_resources(self):
        self.assertEqual(
            self.filtered_instance_ids(
                resources=[str(self.matching.pk), str(self.non_matching.pk)]
            ),
            {str(self.matching.pk)},
        )

    def test_get_filtered_instances_only_counts_read_grants(self):
        InclusionRuleGroupPermission.objects.all().delete()
        self.grant(self.make_lifecycle_rule(), "change_resourceinstance")
        self.assertEqual(self.filtered_instance_ids(), set())

    def test_get_filtered_instances_keeps_explicit_and_owned_resources(self):
        self.framework.assign_perm(
            "view_resourceinstance", self.group, self.non_matching
        )
        ResourceInstance.objects.filter(pk=self.other_graph_active.pk).update(
            principaluser=self.user
        )
        self.assertEqual(
            self.filtered_instance_ids(),
            {
                str(self.matching.pk),
                str(self.also_matching.pk),
                str(self.non_matching.pk),
                str(self.other_graph_active.pk),
            },
        )

    def test_get_filtered_instances_ignores_rules_of_other_groups(self):
        outsider = User.objects.create(username="outsider")
        self.assertEqual(self.filtered_instance_ids(user=outsider), set())

    def test_get_filtered_instances_superuser_gets_requested_resources(self):
        superuser = User.objects.create(username="rules superuser", is_superuser=True)
        requested = [str(self.non_matching.pk)]
        self.assertEqual(
            self.filtered_instance_ids(user=superuser, resources=requested),
            set(requested),
        )

    def test_get_filtered_instances_adds_rule_matches_to_elasticsearch_results(self):
        with mock.patch.object(default_deny_settings, "ELASTICSEARCH_ENABLED", True):
            is_exclusive, instances = self.framework.get_filtered_instances(
                self.user,
                search_engine=SearchEngineInstance,
                resources=[str(self.matching.pk), str(self.non_matching.pk)],
            )
        self.assertTrue(is_exclusive)
        self.assertEqual(instances, [str(self.matching.pk)])

    framework_logger = (
        "arches_abac_permissions.permissions.arches_abac_permission_framework"
    )

    def broken_rules(self):
        return [
            make_rule(modulename="lifecycle_state_rule.py", classname="Missing"),
        ]

    def test_get_perms_ignores_broken_rule(self):
        for rule in self.broken_rules():
            with self.subTest(rule=rule.classname):
                self.grant(rule, "change_resourceinstance")
                with self.assertLogs(self.framework_logger, "ERROR"):
                    perms = self.framework.get_perms(self.user, self.matching)
                self.assertIn("view_resourceinstance", perms)
                self.assertNotIn("change_resourceinstance", perms)

    def test_filter_resource_queryset_ignores_broken_rule(self):
        for rule in self.broken_rules():
            with self.subTest(rule=rule.classname):
                self.grant(rule, "view_resourceinstance")
                with self.assertLogs(self.framework_logger, "ERROR"):
                    filtered = self.framework.filter_resource_queryset(
                        self.user, ResourceInstance.objects.filter(graph=self.graph)
                    )
                self.assertEqual(set(filtered), {self.matching, self.also_matching})

    def test_broken_rule_logs_error_once_per_kind_of_failure(self):
        with mock.patch.object(LifecycleStateRule, "matches_resource") as matches:
            with self.assertLogs(self.framework_logger, "WARNING") as logs:
                for error in (ValueError, ValueError, KeyError, KeyError):
                    matches.side_effect = error
                    self.framework.get_perms(self.user, self.matching)
        self.assertEqual(
            [record.levelname for record in logs.records],
            ["ERROR", "WARNING", "ERROR", "WARNING"],
        )

    def test_get_perms_raises_database_error(self):
        with mock.patch.object(
            LifecycleStateRule, "matches_resource", side_effect=DatabaseError
        ):
            with self.assertRaises(DatabaseError):
                self.framework.get_perms(self.user, self.matching)

    def test_filter_resource_queryset_raises_database_error(self):
        with (
            mock.patch.object(
                LifecycleStateRule, "get_matching_resources", side_effect=DatabaseError
            ),
            mock.patch.object(
                LifecycleStateRule, "get_resource_filter", side_effect=DatabaseError
            ),
        ):
            with self.assertRaises(DatabaseError):
                self.framework.filter_resource_queryset(
                    self.user, ResourceInstance.objects.filter(graph=self.graph)
                )


class InclusionRuleValidationTests(LifecycleTestCase):
    def assertInvalid(self, rule, field):
        with self.assertRaises(ValidationError) as cm:
            rule.clean()
        if field:
            self.assertIn(field, cm.exception.message_dict)

    def test_valid_rule(self):
        self.make_lifecycle_rule().clean()

    def test_rule_class_without_definition_checks(self):
        make_rule(modulename="search_rule.py", classname="SearchRule").clean()

    def test_missing_rule_class(self):
        self.assertInvalid(make_rule(), None)
        self.assertInvalid(make_rule(modulename="search_rule.py"), None)

    def test_unknown_rule_class(self):
        self.assertInvalid(
            make_rule(modulename="lifecycle_state_rule.py", classname="Missing"),
            "classname",
        )
        self.assertInvalid(
            make_rule(modulename="missing_rule.py", classname="MissingRule"),
            "classname",
        )

    def test_name_in_module_that_is_not_a_rule_class(self):
        for classname in ("GraphModel", "urlencode", "json"):
            with self.subTest(classname=classname):
                self.assertInvalid(
                    make_rule(
                        modulename="lifecycle_state_rule.py", classname=classname
                    ),
                    "classname",
                )

    def test_definition_not_an_object(self):
        for definition in ([], "x", 1):
            with self.subTest(definition=definition):
                self.assertInvalid(
                    make_rule(
                        modulename="lifecycle_state_rule.py",
                        classname="LifecycleStateRule",
                        definition=definition,
                    ),
                    "definition",
                )

    def test_invalid_definition(self):
        rule = make_rule(
            modulename="lifecycle_state_rule.py",
            classname="LifecycleStateRule",
            definition={"graphid": str(self.graph.pk)},
        )
        self.assertInvalid(rule, "definition")
