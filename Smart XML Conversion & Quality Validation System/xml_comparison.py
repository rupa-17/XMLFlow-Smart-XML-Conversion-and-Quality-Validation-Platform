from lxml import etree


def compare_xml_files(old_file, new_file):

    parser = etree.XMLParser(
        resolve_entities=False,
        load_dtd=False,
        no_network=True,
        remove_blank_text=True
    )

    old_tree = etree.parse(str(old_file), parser)
    new_tree = etree.parse(str(new_file), parser)

    old_root = old_tree.getroot()
    new_root = new_tree.getroot()

    differences = []

    def compare_elements(old_element, new_element, path):

        if old_element.tag != new_element.tag:

            differences.append({
                "type": "Changed",
                "element": path,
                "old_value": old_element.tag,
                "new_value": new_element.tag
            })

            return

        old_text = (old_element.text or "").strip()
        new_text = (new_element.text or "").strip()

        if old_text != new_text:

            differences.append({
                "type": "Changed",
                "element": path,
                "old_value": old_text,
                "new_value": new_text
            })

        old_attributes = old_element.attrib
        new_attributes = new_element.attrib

        for attribute in set(old_attributes) | set(new_attributes):

            old_value = old_attributes.get(attribute)
            new_value = new_attributes.get(attribute)

            if old_value != new_value:

                differences.append({
                    "type": "Changed",
                    "element": f"{path}/@{attribute}",
                    "old_value": old_value or "Not present",
                    "new_value": new_value or "Not present"
                })

        old_children = list(old_element)
        new_children = list(new_element)

        max_length = max(len(old_children), len(new_children))

        for index in range(max_length):

            if index >= len(old_children):

                child = new_children[index]

                differences.append({
                    "type": "Added",
                    "element": f"{path}/{child.tag}",
                    "old_value": "Not present",
                    "new_value": (child.text or "").strip()
                })

            elif index >= len(new_children):

                child = old_children[index]

                differences.append({
                    "type": "Removed",
                    "element": f"{path}/{child.tag}",
                    "old_value": (child.text or "").strip(),
                    "new_value": "Not present"
                })

            else:

                old_child = old_children[index]
                new_child = new_children[index]

                compare_elements(
                    old_child,
                    new_child,
                    f"{path}/{old_child.tag}"
                )

    compare_elements(old_root, new_root, f"/{old_root.tag}")

    return differences