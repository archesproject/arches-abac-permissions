from django.apps import apps
from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.db import transaction
from django.utils import translation
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from arches_abac_permissions.models import InclusionRule
from arches_abac_permissions.rule_types import RuleType

CURRENT_USER_OPERATORS = {"IS_CURRENT_USER", "IS_NOT_CURRENT_USER"}

# arches-search is optional, and this module is imported at startup by apps.py.
ARCHES_SEARCH_INSTALLED = apps.is_installed("arches_search")
if ARCHES_SEARCH_INSTALLED:
    from arches_search.utils.advanced_search.advanced_search import (
        AdvancedSearchQueryCompiler,
    )


def _values(node, key):
    """Every value stored under key, at any depth of a JSON payload."""
    found = []
    if isinstance(node, dict):
        for node_key, value in node.items():
            if node_key == key:
                found.append(value)
            found += _values(value, key)
    elif isinstance(node, list):
        for item in node:
            found += _values(item, key)
    return found


def _is_blank(value):
    """Whether an operand value is empty however it is wrapped: None, blank text, or only blanks."""
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, list):
        return all(_is_blank(item) for item in value)
    if isinstance(value, dict):
        # A language's entry, {"value": ..., "direction": ...}, is blank by its value alone.
        if "value" in value:
            return _is_blank(value["value"])
        return all(_is_blank(item) for item in value.values())
    return False


def _has_clause(group):
    """Whether a query group, or a group nested under it, has a clause."""
    if not isinstance(group, dict):
        return False
    if group.get("clauses"):
        return True
    return any(_has_clause(subgroup) for subgroup in group.get("groups") or [])


class SearchRule(InclusionRule):
    """
    Rule matching the resources an arches-search advanced search query matches.

    definition: {"advanced_search_query": <one graph's arches-search query>}
    """

    rule_type = RuleType(
        key="search",
        label=gettext_lazy("Resource matches an Advanced Search"),
        description=gettext_lazy(
            "Matches the resources an arches-search advanced search query finds"
        ),
        icon="pi pi-search",
        definition_keys=("advanced_search_query",),
        required_app="arches_search",
    )

    @classmethod
    def clean_definition(cls, raw_definition, definition_keys):
        # The query is nested JSON, which the default would turn into a string.
        return {"advanced_search_query": raw_definition.get("advanced_search_query")}

    @classmethod
    def compile(cls, inclusion_rule):
        """The lazy queryset the rule's query matches. Raises ValidationError if it can't be built."""
        if not ARCHES_SEARCH_INSTALLED:
            raise ValidationError(_("Search rules require arches-search."))
        query = inclusion_rule.definition["advanced_search_query"]
        try:
            with translation.override(settings.LANGUAGE_CODE):
                return AdvancedSearchQueryCompiler(query, user=None).compile()
        except (ValueError, NotImplementedError, ObjectDoesNotExist) as error:
            raise ValidationError(str(error))

    @classmethod
    def validate_definition(cls, inclusion_rule):
        if not ARCHES_SEARCH_INSTALLED:
            raise ValidationError(_("Search rules require arches-search."))
        definition = inclusion_rule.definition
        if (
            not isinstance(definition, dict)
            or definition.keys() != {"advanced_search_query"}
            or not isinstance(definition["advanced_search_query"], dict)
        ):
            raise ValidationError(
                _(
                    'A search rule\'s definition must be {"advanced_search_query": {...}}.'
                )
            )
        query = definition["advanced_search_query"]
        if not _has_clause(query):
            raise ValidationError(
                _("A search rule's query must have at least one clause.")
            )
        if CURRENT_USER_OPERATORS.intersection(_values(query, "operator")):
            raise ValidationError(
                _(
                    "Search rules can't use 'is me' or 'is not me': a rule doesn't "
                    "run as any one user."
                )
            )
        for operands in _values(query, "operands"):
            for operand in operands:
                if (
                    isinstance(operand, dict)
                    and "value" in operand
                    and _is_blank(operand["value"])
                ):
                    raise ValidationError(
                        _("A search rule's query can't have an empty value.")
                    )
        try:
            with transaction.atomic():
                cls.compile(inclusion_rule).exists()
        except ValidationError:
            raise
        except Exception as error:
            raise ValidationError(
                _("The query can't be run: %(error)s") % {"error": error}
            )

    @classmethod
    def get_matching_resources(cls, inclusion_rule):
        return cls.compile(inclusion_rule)

    @classmethod
    def matches_resource(cls, inclusion_rule, resource):
        return cls.compile(inclusion_rule).filter(pk=resource.pk).exists()

    @classmethod
    def get_search_rule_url(cls, inclusion_rule):
        return False

    class Meta:
        proxy = True
        app_label = "arches_abac_permissions"
