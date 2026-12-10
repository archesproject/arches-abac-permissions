import json
from unittest import mock, skipUnless
from urllib.parse import urlencode

from django.contrib.auth.models import Group, Permission, User
from django.core.exceptions import ValidationError
from django.test import override_settings

from arches.app.models.models import GraphModel
from arches.app.models.system_settings import settings
from arches.app.search.elasticsearch_dsl_builder import Query, Terms
from arches.app.search.mappings import RESOURCES_INDEX
from arches.app.search.search_engine_factory import SearchEngineFactory
from arches_abac_permissions.models import InclusionRuleGroupPermission
from arches_abac_permissions.permissions.arches_abac_permission_framework import (
    ArchesAbacPermissionFramework,
)
from arches_abac_permissions.rules import elasticsearch_rule
from arches_abac_permissions.rules.elasticsearch_rule import (
    ElasticsearchRule,
    narrows,
    search_resource_ids,
)
from tests.test_inclusion_rules import LifecycleTestCase, make_rule
from tests.test_search_filters import dsl, elasticsearch_available


def make_elasticsearch_rule(**params):
    query_string = urlencode({key: json.dumps(value) for key, value in params.items()})
    return make_rule(
        modulename="elasticsearch_rule.py",
        classname="ElasticsearchRule",
        definition={"query_string": query_string},
    )


class ElasticsearchRuleTestCase(LifecycleTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        # Search leaves out resources of inactive models.
        GraphModel.objects.filter(pk__in=[cls.graph.pk, cls.other_graph.pk]).update(
            is_active=True
        )

    def setUp(self):
        elasticsearch_rule.COMPILED.clear()

    def graph_rule(self, graph=None):
        return make_elasticsearch_rule(
            **{
                "resource-type-filter": [
                    {"graphid": str((graph or self.graph).pk), "inverted": False}
                ]
            }
        )


# Running a search needs Elasticsearch; ElasticsearchRuleSearchTests covers it.
@mock.patch.object(elasticsearch_rule, "check_runs", mock.Mock())
class ElasticsearchRuleTests(ElasticsearchRuleTestCase):
    def test_get_class_module(self):
        self.assertIs(self.graph_rule().get_class_module(), ElasticsearchRule)

    def test_search_filter_comes_from_the_search_components(self):
        self.assertIn(
            {"terms": {"graph_id": [str(self.graph.pk)]}},
            dsl(self.graph_rule().get_elasticsearch_filter_for_rule())["bool"][
                "filter"
            ][0]["bool"]["filter"],
        )

    def test_compiles_each_search_once(self):
        first, second = self.graph_rule(), self.graph_rule()
        with mock.patch.object(
            ElasticsearchRule, "compile", wraps=ElasticsearchRule.compile
        ) as compile:
            first.get_elasticsearch_filter_for_rule()
            second.get_elasticsearch_filter_for_rule()
            first.clean()
        # Validation always compiles, so a broken search is never accepted.
        self.assertEqual(compile.call_count, 2)

    def test_recompiles_when_a_resource_model_changes(self):
        rule = self.graph_rule()
        rule.get_elasticsearch_filter_for_rule()
        GraphModel.objects.filter(pk=self.graph.pk).update(is_active=False)
        with mock.patch.object(
            ElasticsearchRule, "compile", wraps=ElasticsearchRule.compile
        ) as compile:
            # Inactive models drop out of a resource-type search.
            self.assertIn(
                {"terms": {"graph_id": []}},
                dsl(rule.get_elasticsearch_filter_for_rule())["bool"]["filter"][0][
                    "bool"
                ]["filter"],
            )
        self.assertEqual(compile.call_count, 1)

    def test_cached_filter_is_not_shared(self):
        rule = self.graph_rule()
        rule.get_elasticsearch_filter_for_rule().filter({"match_all": {}})
        self.assertNotIn(
            {"match_all": {}},
            dsl(rule.get_elasticsearch_filter_for_rule())["bool"]["filter"],
        )

    def test_keeps_only_filtering_components(self):
        params = ElasticsearchRule.parse_definition(
            {
                "query_string": "http://example.org/search"
                "?term-filter=%5B%5D&paging-filter=2&sort-results=asc&language=en"
            }
        )
        self.assertEqual(params, {"term-filter": "[]", "language": "en"})

    def test_searches_in_the_search_language(self):
        rule = make_elasticsearch_rule(
            **{
                "term-filter": [
                    {"type": "string", "value": "castle", "inverted": False}
                ]
            }
        )
        self.assertNotIn(
            "strings.language",
            json.dumps(dsl(rule.get_elasticsearch_filter_for_rule())),
        )
        rule.definition["query_string"] += "&language=en"
        self.assertIn(
            "strings.language",
            json.dumps(dsl(rule.get_elasticsearch_filter_for_rule())),
        )

    def test_leaves_out_resources_of_inactive_models(self):
        rule = make_elasticsearch_rule(ids=[str(self.matching.pk)])
        active = dsl(rule.get_elasticsearch_filter_for_rule())["bool"]["filter"][1]
        self.assertIn(str(self.graph.pk), active["terms"]["graph_id"])
        GraphModel.objects.filter(pk=self.graph.pk).update(is_active=False)
        active = dsl(rule.get_elasticsearch_filter_for_rule())["bool"]["filter"][1]
        self.assertNotIn(str(self.graph.pk), active["terms"]["graph_id"])

    def test_a_nested_search_must_restrict_too(self):
        self.assertFalse(narrows({"nested": {"path": "tiles", "query": {"bool": {}}}}))
        self.assertTrue(
            narrows({"nested": {"path": "tiles", "query": {"term": {"a": "b"}}}})
        )

    @override_settings(ELASTICSEARCH_ENABLED=False)
    def test_refused_without_elasticsearch(self):
        rule = self.graph_rule()
        with self.assertRaisesMessage(ValidationError, "Elasticsearch is turned off"):
            rule.clean()
        with self.assertRaisesMessage(ValidationError, "Elasticsearch is turned off"):
            rule.get_elasticsearch_filter_for_rule()

    def test_valid_definition(self):
        self.graph_rule().clean()

    def test_refuses_parameters_it_does_not_know(self):
        for key in ("custom-filter", "term-filtre"):
            with self.subTest(key=key):
                rule = self.graph_rule()
                rule.definition["query_string"] += f"&{key}=x"
                with self.assertRaisesMessage(ValidationError, f"uses {key}"):
                    rule.clean()

    def test_refuses_a_repeated_parameter(self):
        rule = self.graph_rule()
        rule.definition["query_string"] += "&term-filter=%5B%5D&term-filter=%5B%5D"
        with self.assertRaisesMessage(ValidationError, "repeats term-filter"):
            rule.clean()

    def test_refuses_a_filter_that_restricts_nothing_beside_one_that_does(self):
        rule = self.graph_rule()
        rule.definition["query_string"] += "&ids=%7B%7D"
        with self.assertRaisesMessage(
            ValidationError, "The ids filter doesn't restrict any records"
        ):
            rule.clean()

    def test_accepts_the_search_page_parameters(self):
        rule = self.graph_rule()
        rule.definition["query_string"] += (
            "&tiles=true&format=tilecsv&reportlink=false&precision=6&total=10"
            "&exportsystemvalues=false"
            "&search-view=standard-search-view&paging-filter=1&language=en"
        )
        rule.clean()

    def test_refuses_the_provisional_filter(self):
        rule = self.graph_rule()
        rule.definition["query_string"] += "&provisional-filter=x"
        with self.assertRaisesMessage(ValidationError, "uses provisional-filter"):
            rule.clean()

    def test_invalid_definitions(self):
        for query_string, message in (
            (None, "require a 'query_string'"),
            ("", "at least one of"),
            ("paging-filter=1", "at least one of"),
            ("term-filter=%5B%5D", "doesn't restrict any records"),
            ("term-filter=not-json", "can't be run"),
        ):
            with self.subTest(query_string=query_string):
                rule = make_rule(
                    modulename="elasticsearch_rule.py",
                    classname="ElasticsearchRule",
                    definition={"query_string": query_string},
                )
                with self.assertRaisesMessage(ValidationError, message):
                    rule.clean()


@skipUnless(elasticsearch_available(), "Elasticsearch is not available")
class ElasticsearchRuleSearchTests(ElasticsearchRuleTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        se = SearchEngineFactory().create()
        cls.indexed = (cls.matching, cls.other_graph_active)
        for resource in cls.indexed:
            se.index_data(
                index=RESOURCES_INDEX,
                id=str(resource.pk),
                body={
                    "resourceinstanceid": str(resource.pk),
                    "graph_id": str(resource.graph_id),
                },
            )
        se.refresh(index=RESOURCES_INDEX)

    @classmethod
    def tearDownClass(cls):
        se = SearchEngineFactory().create()
        for resource in cls.indexed:
            se.delete(index=RESOURCES_INDEX, id=str(resource.pk))
        super().tearDownClass()

    def test_search_resource_ids_reads_every_page(self):
        ids = [str(resource.pk) for resource in self.indexed]
        search_filter = Terms(field="resourceinstanceid", terms=ids)
        with mock.patch.object(settings, "SEARCH_RESULT_LIMIT", 1):
            self.assertCountEqual(search_resource_ids(search_filter), ids)

    def test_matches_what_search_finds(self):
        rule = self.graph_rule()
        self.assertEqual(set(rule.get_matching_resources()), {self.matching})
        self.assertTrue(rule.matches_resource(self.matching))
        self.assertFalse(rule.matches_resource(self.other_graph_active))
        # Matching follows the index, so unindexed resources never match.
        self.assertFalse(rule.matches_resource(self.also_matching))

    def test_refuses_a_search_elasticsearch_cannot_run(self):
        rule = make_elasticsearch_rule(
            **{
                "term-filter": [
                    {"type": "string", "value": "castle* AND", "inverted": False}
                ]
            }
        )
        with self.assertRaisesMessage(ValidationError, "can't run the search"):
            rule.clean()

    def searcher(self, *grants):
        group = Group.objects.create(name="searchers")
        user = User.objects.create(username="searcher")
        user.groups.add(group)
        for rule, codename in grants:
            InclusionRuleGroupPermission.objects.create(
                rule=rule, group=group
            ).permissions.set(Permission.objects.filter(codename=codename))
        return user

    def test_record_check_asks_search_once_for_all_rules(self):
        framework = ArchesAbacPermissionFramework()
        broken = make_rule(
            modulename="elasticsearch_rule.py",
            classname="ElasticsearchRule",
            definition={},
        )
        user = self.searcher(
            (self.graph_rule(), "view_resourceinstance"),
            (self.graph_rule(self.other_graph), "change_resourceinstance"),
            (broken, "delete_resourceinstance"),
        )
        with (
            mock.patch.object(
                Query, "search", autospec=True, side_effect=Query.search
            ) as search,
            self.assertLogs(
                "arches_abac_permissions.permissions.arches_abac_permission_framework"
            ),
        ):
            perms = framework.get_abac_perms(user, self.matching)
        self.assertEqual(perms, {"view_resourceinstance"})
        self.assertEqual(search.call_count, 1)

    def test_a_search_elasticsearch_refuses_leaves_other_rules_working(self):
        framework = ArchesAbacPermissionFramework()
        refused = make_elasticsearch_rule(
            **{
                "term-filter": [
                    {"type": "string", "value": "castle* AND", "inverted": False}
                ]
            }
        )
        user = self.searcher(
            (self.graph_rule(), "view_resourceinstance"),
            (refused, "change_resourceinstance"),
        )
        with self.assertLogs(
            "arches_abac_permissions.permissions.arches_abac_permission_framework"
        ):
            perms = framework.get_abac_perms(user, self.matching)
        self.assertEqual(perms, {"view_resourceinstance"})
