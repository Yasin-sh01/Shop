from django import template

register = template.Library()


@register.filter
def product_name(product, language):
    return product.localized_value("name", language)


@register.filter
def product_description(product, language):
    return product.localized_value("description", language)
