from typing import get_args

from src.extraction.models import FactCategory
from src.soap.template import (
    DEFAULT_TEMPLATE_ID,
    SOAP_SECTION_ORDER,
    SOAPTemplateRegistry,
    load_soap_render_template,
)


def test_general_medicine_is_canonical_render_fallback():
    template = load_soap_render_template()

    assert template.template_id == DEFAULT_TEMPLATE_ID
    assert template.version == "2.0.0"
    assert tuple(template.sections) == SOAP_SECTION_ORDER
    categories = {category for section in template.sections.values() for category in section.category_order}
    assert categories == set(get_args(FactCategory))
    assert template.few_shot_examples
    for section in template.sections.values():
        assert section.required_fields
        assert section.instructions
        assert section.instruction == " ".join(section.instructions)


def test_registry_get_without_id_uses_general_fallback():
    assert SOAPTemplateRegistry().get().template_id == DEFAULT_TEMPLATE_ID
