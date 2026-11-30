
from pathlib import Path
from lxml import etree


def search_xml_files(input_folder, choice, search_value):

    input_folder = Path(input_folder)
    results = []

    search_value = str(search_value).strip()

    if not search_value:
        return [], "Please enter an XPath expression."

    # Only allow XPath read/search expressions
    if not search_value.startswith(("/", ".", "(")):
        return [], "Enter a valid XPath expression starting with /, ., or (."

    try:
        xpath_expression = etree.XPath(search_value)
    except etree.XPathSyntaxError as error:
        return [], f"Invalid XPath expression: {error}"

    xml_files = list(input_folder.glob("*.xml"))

    for file_path in xml_files:

        try:
            parser = etree.XMLParser(
                resolve_entities=False,
                load_dtd=False,
                no_network=True,
                recover=False,
                huge_tree=False
            )

            tree = etree.parse(str(file_path), parser)

            matches = xpath_expression(tree)

            details = []

            for item in matches:

                if isinstance(item, etree._Element):

                    value = "".join(item.itertext()).strip()

                    details.append({
                        "tag": item.tag,
                        "value": value or "(Empty element)"
                    })

                else:

                    details.append({
                        "tag": "XPath Result",
                        "value": str(item)
                    })

            if details:
                results.append({
                    "filename": file_path.name,
                    "details": details
                })

        except (etree.XMLSyntaxError, etree.XPathError, OSError):
            continue

    return results, None
