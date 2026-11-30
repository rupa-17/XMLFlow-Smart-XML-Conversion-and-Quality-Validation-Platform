
from lxml import etree
from pathlib import Path
from datetime import datetime

# Project folders
input_folder = Path("input")
output_folder = Path("output")

# Store batch report
report = []

report.append("SMART XML BATCH PROCESSING REPORT")
report.append("=" * 45)
report.append("Date and Time: " + str(datetime.now()))
report.append("")

# Step 1: Load source XSD
source_xsd = etree.parse("schemas/employee.xsd")
source_schema = etree.XMLSchema(source_xsd)

# Step 2: Load target XSD
target_xsd = etree.parse("schemas/employee_target.xsd")
target_schema = etree.XMLSchema(target_xsd)

# Step 3: Load DTD
dtd = etree.DTD("schemas/employee.dtd")

# Step 4: Load XSLT
xslt_file = etree.parse(
    "transformations/employee_transform.xslt"
)
transformer = etree.XSLT(xslt_file)

# Step 5: Find all XML files
xml_files = list(input_folder.glob("*.xml"))

print("================================")
print("     XML BATCH PROCESSING")
print("================================")

print("Total XML Files Found:", len(xml_files))

success_count = 0
failure_count = 0

# Step 6: Process each XML file
for file_path in xml_files:

    print("\nProcessing:", file_path.name)
    report.append("File: " + file_path.name)

    try:

        # Read source XML
        source_xml = etree.parse(str(file_path))

        # Validate source XML using DTD
        if not dtd.validate(source_xml):
            raise ValueError(
                "DTD validation failed: " +
                str(dtd.error_log)
            )

        print("DTD Validation: SUCCESS")
        report.append("DTD Validation: SUCCESS")

        # Validate source XML using XSD
        if not source_schema.validate(source_xml):
            raise ValueError(
                "Source XSD validation failed: " +
                str(source_schema.error_log)
            )

        print("Source XSD Validation: SUCCESS")
        report.append("Source XSD Validation: SUCCESS")

        # Transform XML
        result = transformer(source_xml)

        # Validate target XML
        target_tree = etree.ElementTree(result.getroot())

        if not target_schema.validate(target_tree):
            raise ValueError(
                "Target XSD validation failed: " +
                str(target_schema.error_log)
            )

        print("Target XSD Validation: SUCCESS")
        report.append("Target XSD Validation: SUCCESS")

        # Generate output filename
        output_file = output_folder / (
            file_path.stem + "_target.xml"
        )

        # Save transformed XML
        result.write(
            str(output_file),
            encoding="UTF-8",
            xml_declaration=True,
            pretty_print=True
        )

        print("Status: SUCCESS")
        print("Output:", output_file.name)

        report.append("Status: SUCCESS")
        report.append("Output: " + output_file.name)

        success_count += 1

    except Exception as error:

        print("Status: FAILED")
        print("Error:", error)

        report.append("Status: FAILED")
        report.append("Error: " + str(error))

        failure_count += 1

    report.append("")

# Step 7: Add batch summary
report.append("=" * 45)
report.append("BATCH SUMMARY")
report.append("Total Files: " + str(len(xml_files)))
report.append("Successful: " + str(success_count))
report.append("Failed: " + str(failure_count))

# Step 8: Generate batch report
with open(
    "reports/batch_report.txt",
    "w",
    encoding="utf-8"
) as file:

    file.write("\n".join(report))

print("\n================================")
print("BATCH PROCESSING COMPLETED")
print("Successful:", success_count)
print("Failed:", failure_count)
print("Report: reports/batch_report.txt")
