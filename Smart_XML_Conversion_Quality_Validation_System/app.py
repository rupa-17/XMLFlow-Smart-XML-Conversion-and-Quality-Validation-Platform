
import csv
import io
import html
import json
import uuid
import tempfile
import os

from functools import wraps
from pathlib import Path
from datetime import datetime

from flask import (
    Flask,
    render_template,
    send_from_directory,
    request,
    redirect,
    url_for,
    session,
    flash,
    abort
)

from lxml import etree
def build_xml_tree(element):
    return {
        "tag": element.tag,
        "text": (element.text or "").strip(),
        "attributes": dict(element.attrib),
        "children": [
            build_xml_tree(child)
            for child in element
        ]
    }

from werkzeug.security import (
    generate_password_hash,
    check_password_hash
)

from werkzeug.utils import secure_filename

from database import init_db, get_db_connection
from advance_search import search_xml_files
from xml_comparison import compare_xml_files


# =========================================================
# 1. FLASK APPLICATION AND FOLDERS
# =========================================================

app = Flask(__name__)

app.secret_key = os.environ.get(
    "XMLFLOW_SECRET_KEY",
    "xmlflow-development-secret-key"
)

BASE_DIR = Path(__file__).resolve().parent

INPUT_FOLDER = BASE_DIR / "input"
OUTPUT_FOLDER = BASE_DIR / "output"
REPORT_FOLDER = BASE_DIR / "reports"
SCHEMA_FOLDER = BASE_DIR / "schemas"
TRANSFORMATION_FOLDER = BASE_DIR / "transformations"

DTD_FILE = SCHEMA_FOLDER / "employee.dtd"
SOURCE_XSD_FILE = SCHEMA_FOLDER / "employee.xsd"
TARGET_XSD_FILE = SCHEMA_FOLDER / "employee_target.xsd"
XSLT_FILE = TRANSFORMATION_FOLDER / "employee_transform.xslt"

for folder in [
    INPUT_FOLDER,
    OUTPUT_FOLDER,
    REPORT_FOLDER,
    SCHEMA_FOLDER,
    TRANSFORMATION_FOLDER
]:
    folder.mkdir(parents=True, exist_ok=True)

app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024
app.config["UPLOAD_FOLDER"] = str(INPUT_FOLDER)

ALLOWED_EXTENSIONS = {"xml"}

init_db()


# =========================================================
# 2. DATABASE UPDATE
# =========================================================

def ensure_database_columns():

    connection = get_db_connection()

    try:

        columns = connection.execute(
            "PRAGMA table_info(processing_history)"
        ).fetchall()

        column_names = [column["name"] for column in columns]

        if "details" not in column_names:

            connection.execute(
                "ALTER TABLE processing_history ADD COLUMN details TEXT"
            )

        connection.commit()

    finally:
        connection.close()


ensure_database_columns()


# =========================================================
# 3. LOGIN REQUIRED DECORATOR
# =========================================================

def login_required(function):

    @wraps(function)
    def decorated_function(*args, **kwargs):

        if "user_id" not in session:

            flash(
                "Please login to continue.",
                "warning"
            )

            return redirect(url_for("login"))

        return function(*args, **kwargs)

    return decorated_function


# =========================================================
# 4. HELPER FUNCTIONS
# =========================================================

def allowed_file(filename):

    return (
        bool(filename)
        and "." in filename
        and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS
    )


def get_current_user_id():
    return session.get("user_id")


def get_history_record(result_id):

    connection = get_db_connection()

    try:

        record = connection.execute(
            """
            SELECT *
            FROM processing_history
            WHERE id = ? AND user_id = ?
            """,
            (result_id, get_current_user_id())
        ).fetchone()

        return record

    finally:
        connection.close()


def create_safe_xml_parser():

    return etree.XMLParser(
        resolve_entities=False,
        load_dtd=False,
        no_network=True,
        remove_blank_text=True,
        recover=False,
        huge_tree=False
    )


def get_user_xslt_output(filename, extension=None):

    safe_filename = secure_filename(filename)

    if safe_filename != filename:
        abort(404)

    expected_prefix = f"xslt_{get_current_user_id()}_"

    if not filename.startswith(expected_prefix):
        abort(404)

    if extension and not filename.lower().endswith(extension):
        abort(404)

    output_path = OUTPUT_FOLDER / safe_filename

    if not output_path.is_file():
        abort(404)

    return output_path


# =========================================================
# 5. XML TREE BUILDER
# =========================================================


def process_single_xml(
    filename,
    dtd_path=None,
    source_xsd_path=None,
    xslt_path=None,
    target_xsd_path=None
):

    input_path = INPUT_FOLDER / filename
    output_filename = Path(filename).stem + "_target.xml"
    output_path = OUTPUT_FOLDER / output_filename

    stages = []
    final_status = "FAILED"
    final_message = "XML processing failed."
    output_file = None

    def add_stage(name, status, message):
        stages.append({
            "name": name,
            "status": status,
            "message": str(message)
        })

    try:

        if not input_path.is_file():
            raise FileNotFoundError("Input XML file was not found.")

        xml_document = etree.parse(
            str(input_path),
            create_safe_xml_parser()
        )

        root = xml_document.getroot()
        root_name = etree.QName(root).localname.lower()
        is_employee = root_name == "employee"

        add_stage(
            "XML Parsing",
            "SUCCESS",
            "XML is well-formed and parsed successfully."
        )

        # Use Employee schemas only for Employee XML.

        if is_employee:

            if dtd_path is None and DTD_FILE.is_file():
                dtd_path = DTD_FILE

            if source_xsd_path is None and SOURCE_XSD_FILE.is_file():
                source_xsd_path = SOURCE_XSD_FILE

            if xslt_path is None and XSLT_FILE.is_file():
                xslt_path = XSLT_FILE

            if target_xsd_path is None and TARGET_XSD_FILE.is_file():
                target_xsd_path = TARGET_XSD_FILE

        # DTD VALIDATION

        if dtd_path:

            dtd = etree.DTD(str(dtd_path))

            if dtd.validate(xml_document):
                add_stage(
                    "DTD Validation",
                    "SUCCESS",
                    "XML matches the supplied DTD schema."
                )
            else:
                message = "; ".join(
                    error.message for error in dtd.error_log
                )
                add_stage("DTD Validation", "FAILED", message)
                raise ValueError("DTD validation failed: " + message)

        else:
            add_stage(
                "DTD Validation",
                "SKIPPED",
                "No DTD schema was supplied."
            )

        # SOURCE XSD VALIDATION

        if source_xsd_path:

            schema_document = etree.parse(
                str(source_xsd_path),
                create_safe_xml_parser()
            )

            source_schema = etree.XMLSchema(schema_document)

            if source_schema.validate(xml_document):
                add_stage(
                    "Source XSD Validation",
                    "SUCCESS",
                    "XML matches the supplied source XSD schema."
                )
            else:
                message = "; ".join(
                    error.message for error in source_schema.error_log
                )
                add_stage("Source XSD Validation", "FAILED", message)
                raise ValueError(
                    "Source XSD validation failed: " + message
                )

        else:
            add_stage(
                "Source XSD Validation",
                "SKIPPED",
                "No source XSD schema was supplied."
            )

        # XSLT TRANSFORMATION

        if xslt_path:

            xslt_document = etree.parse(
                str(xslt_path),
                create_safe_xml_parser()
            )

            transformer = etree.XSLT(
                xslt_document,
                access_control=etree.XSLTAccessControl.DENY_ALL
            )

            transformed_document = transformer(xml_document)

            add_stage(
                "XSLT Transformation",
                "SUCCESS",
                "XML was transformed using the supplied stylesheet."
            )

        else:

            transformed_document = xml_document

            add_stage(
                "XSLT Transformation",
                "SKIPPED",
                "No XSLT supplied. XML data is preserved and formatted."
            )

        # TARGET XSD VALIDATION

        if target_xsd_path:

            target_document = etree.parse(
                str(target_xsd_path),
                create_safe_xml_parser()
            )

            target_schema = etree.XMLSchema(target_document)

            if target_schema.validate(transformed_document):
                add_stage(
                    "Target XSD Validation",
                    "SUCCESS",
                    "Output XML matches the supplied target XSD schema."
                )
            else:
                message = "; ".join(
                    error.message for error in target_schema.error_log
                )
                add_stage("Target XSD Validation", "FAILED", message)
                raise ValueError(
                    "Target XSD validation failed: " + message
                )

        else:
            add_stage(
                "Target XSD Validation",
                "SKIPPED",
                "No target XSD schema was supplied."
            )

        # SAVE OUTPUT - CORRECT INDENTATION

        transformed_document.write(
            str(output_path),
            encoding="UTF-8",
            xml_declaration=True,
            pretty_print=True
        )

        if not output_path.is_file() or output_path.stat().st_size == 0:
            raise OSError("Output XML file could not be generated.")

        output_file = output_filename

        add_stage(
            "Output Generation",
            "SUCCESS",
            "Formatted output XML generated successfully."
        )

        final_status = "SUCCESS"
        final_message = "XML processing completed successfully."

    except Exception as error:

        final_status = "FAILED"
        final_message = str(error)

        if output_path.exists() and output_file is None:
            try:
                output_path.unlink()
            except OSError:
                pass

        if not stages or stages[-1]["status"] == "SUCCESS":
            add_stage("Processing", "FAILED", final_message)

    # SAVE HISTORY

    connection = get_db_connection()

    try:

        cursor = connection.execute(
            """
            INSERT INTO processing_history
            (
                user_id, input_file, output_file,
                status, message, details
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                get_current_user_id(),
                filename,
                output_file,
                final_status,
                final_message,
                json.dumps(stages)
            )
        )

        result_id = cursor.lastrowid
        connection.commit()

    finally:
        connection.close()

    # GENERATE REPORT

    report_path = REPORT_FOLDER / f"report_{result_id}.txt"

    with open(report_path, "w", encoding="utf-8") as report:

        report.write("XMLFLOW - PROCESSING REPORT\n")
        report.write("=" * 50 + "\n\n")
        report.write(f"Report ID: {result_id}\n")
        report.write(f"Input File: {filename}\n")
        report.write(f"Output File: {output_file or 'Not generated'}\n")
        report.write(f"Status: {final_status}\n")
        report.write(f"Message: {final_message}\n")
        report.write(
            "Processed At: "
            f"{datetime.now().strftime('%d-%m-%Y %H:%M:%S')}\n"
        )

        report.write("\nPROCESSING DETAILS\n")
        report.write("-" * 50 + "\n")

        for stage in stages:
            report.write(f"\nStage: {stage['name']}\n")
            report.write(f"Status: {stage['status']}\n")
            report.write(f"Message: {stage['message']}\n")

    return {
        "id": result_id,
        "filename": filename,
        "output_file": output_file,
        "status": final_status,
        "message": final_message,
        "stages": stages
    }

# =========================================================
# 7. PROCESS MULTIPLE XML FILES
# =========================================================

def process_xml_files(only_filename=None):

    if only_filename:

        xml_files = [only_filename]

    else:

        connection = get_db_connection()

        try:

            records = connection.execute(
                """
                SELECT DISTINCT input_file
                FROM processing_history
                WHERE user_id = ?
                """,
                (get_current_user_id(),)
            ).fetchall()

            xml_files = [
                record["input_file"]
                for record in records
                if record["input_file"]
                and (INPUT_FOLDER / record["input_file"]).is_file()
            ]

        finally:
            connection.close()

    results = []

    for filename in xml_files:

        results.append(
            process_single_xml(filename)
        )

    total = len(results)

    success_count = sum(
        1 for result in results
        if result["status"] == "SUCCESS"
    )

    failed_count = total - success_count

    return results, total, success_count, failed_count


# =========================================================
# 8. DASHBOARD
# =========================================================

@app.route("/")
@login_required
def index():

    connection = get_db_connection()

    try:

        user_id = get_current_user_id()

        total = connection.execute(
            """
            SELECT COUNT(*)
            FROM processing_history
            WHERE user_id = ?
            """,
            (user_id,)
        ).fetchone()[0]

        success = connection.execute(
            """
            SELECT COUNT(*)
            FROM processing_history
            WHERE user_id = ? AND status = 'SUCCESS'
            """,
            (user_id,)
        ).fetchone()[0]

        failed = connection.execute(
            """
            SELECT COUNT(*)
            FROM processing_history
            WHERE user_id = ? AND status = 'FAILED'
            """,
            (user_id,)
        ).fetchone()[0]

        success_rate = round(
            (success / total) * 100, 1
        ) if total > 0 else 0

        converted = connection.execute(
            """
            SELECT COUNT(*)
            FROM processing_history
            WHERE user_id = ?
            AND status = 'SUCCESS'
            AND output_file IS NOT NULL
            """,
            (user_id,)
        ).fetchone()[0]

        recent_activity = connection.execute(
            """
            SELECT
                input_file,
                output_file,
                status,
                message,
                processed_at
            FROM processing_history
            WHERE user_id = ?
            ORDER BY processed_at DESC, id DESC
            LIMIT 5
            """,
            (user_id,)
        ).fetchall()

        monthly_records = connection.execute(
            """
            SELECT
                strftime('%Y-%m', processed_at) AS month,
                COUNT(*) AS total,
                SUM(
                    CASE WHEN status = 'SUCCESS'
                    THEN 1 ELSE 0 END
                ) AS successful,
                SUM(
                    CASE WHEN status = 'FAILED'
                    THEN 1 ELSE 0 END
                ) AS failed
            FROM processing_history
            WHERE user_id = ?
            GROUP BY strftime('%Y-%m', processed_at)
            ORDER BY month DESC
            LIMIT 6
            """,
            (user_id,)
        ).fetchall()

        monthly_records = list(reversed(monthly_records))

        monthly_labels = []
        monthly_totals = []
        monthly_success = []
        monthly_failed = []

        for record in monthly_records:

            try:

                month_name = datetime.strptime(
                    record["month"], "%Y-%m"
                ).strftime("%b %Y")

            except (ValueError, TypeError):

                month_name = record["month"] or "Unknown"

            monthly_labels.append(month_name)
            monthly_totals.append(record["total"])
            monthly_success.append(record["successful"] or 0)
            monthly_failed.append(record["failed"] or 0)

    finally:
        connection.close()

    return render_template(
        "index.html",
        total=total,
        success=success,
        failed=failed,
        reports=total,
        success_rate=success_rate,
        converted=converted,
        recent_activity=recent_activity,
        monthly_labels=monthly_labels,
        monthly_totals=monthly_totals,
        monthly_success=monthly_success,
        monthly_failed=monthly_failed,
        current_date=datetime.now().strftime("%d %b %Y")
    )


# =========================================================
# 9. UPLOAD AND CONVERT
# =========================================================


@app.route("/upload", methods=["GET", "POST"])
@login_required
def upload():

    if request.method == "POST":

        uploaded_file = request.files.get("xml_file")

        if not uploaded_file or not uploaded_file.filename:
            flash("Please select an XML file.", "danger")
            return redirect(url_for("upload"))

        if not allowed_file(uploaded_file.filename):
            flash("Only XML files are allowed.", "danger")
            return redirect(url_for("upload"))

        filename = secure_filename(uploaded_file.filename)

        if not filename:
            flash("Invalid XML filename.", "danger")
            return redirect(url_for("upload"))

        optional_files = {
            "dtd_file": (".dtd", "dtd_file"),
            "xsd_file": (".xsd", "source_xsd_file"),
            "xslt_file": ((".xslt", ".xsl"), "xslt_file"),
            "target_xsd_file": (".xsd", "target_xsd_file")
        }

        # Check optional file extensions

        for field_name, (extensions, label) in optional_files.items():

            selected_file = request.files.get(field_name)

            if selected_file and selected_file.filename:

                if isinstance(extensions, str):
                    extensions = (extensions,)

                extension = Path(selected_file.filename).suffix.lower()

                if extension not in extensions:
                    flash(
                        f"Invalid file type for {label}.",
                        "danger"
                    )
                    return redirect(url_for("upload"))

        # Save the main XML file

        save_path = INPUT_FOLDER / filename
        uploaded_file.save(str(save_path))

        # Temporarily save schemas and stylesheet.
        # They are used during processing and then cleaned up.

        try:

            with tempfile.TemporaryDirectory() as temp_dir:

                temp_folder = Path(temp_dir)

                saved_paths = {}

                for field_name, (_, label) in optional_files.items():

                    selected_file = request.files.get(field_name)

                    if selected_file and selected_file.filename:

                        extension = Path(
                            selected_file.filename
                        ).suffix.lower()

                        temp_path = temp_folder / f"{label}{extension}"

                        selected_file.save(str(temp_path))

                        saved_paths[label] = temp_path

                result = process_single_xml(
                    filename,
                    dtd_path=saved_paths.get("dtd_file"),
                    source_xsd_path=saved_paths.get("source_xsd_file"),
                    xslt_path=saved_paths.get("xslt_file"),
                    target_xsd_path=saved_paths.get("target_xsd_file")
                )

        except Exception as error:

            flash(
                "Upload processing error: " + str(error),
                "danger"
            )
            return redirect(url_for("upload"))

        return redirect(
            url_for("show_result", result_id=result["id"])
        )

    return render_template("upload.html")



# =========================================================
# 10. RESULTS PAGE
# =========================================================

@app.route("/results/<int:result_id>")
@login_required
def show_result(result_id):

    record = get_history_record(result_id)

    if record is None:
        abort(404)

    try:

        stages = json.loads(record["details"] or "[]")

    except (TypeError, json.JSONDecodeError):

        stages = []

    return render_template(
        "results.html",
        result=record,
        stages=stages
    )


# =========================================================
# 11. XML TREE FILE SELECTION PAGE
# =========================================================

@app.route("/xml-tree")
@login_required
def xml_tree():

    connection = get_db_connection()

    try:

        files = connection.execute(
            """
            SELECT DISTINCT input_file
            FROM processing_history
            WHERE user_id = ?
            ORDER BY input_file
            """,
            (get_current_user_id(),)
        ).fetchall()

    finally:
        connection.close()

    return render_template("xml_tree.html", files=files)


# =========================================================
# 12. XML TREE VIEWER
# =========================================================

@app.route("/tree/<filename>")
@login_required
def xml_tree_viewer(filename):

    safe_filename = secure_filename(filename)

    if safe_filename != filename:
        abort(404)

    connection = get_db_connection()

    try:

        record = connection.execute(
            """
            SELECT id
            FROM processing_history
            WHERE user_id = ? AND input_file = ?
            ORDER BY id DESC
            LIMIT 1
            """,
            (get_current_user_id(), filename)
        ).fetchone()

    finally:
        connection.close()

    if record is None:
        abort(404)

    file_path = INPUT_FOLDER / filename

    if not file_path.is_file():
        abort(404)

    try:

        document = etree.parse(
            str(file_path),
            create_safe_xml_parser()
        )

        tree = build_xml_tree(document.getroot())

    except (etree.XMLSyntaxError, OSError) as error:

        flash("Unable to display XML tree: " + str(error), "danger")
        return redirect(url_for("history"))

    return render_template(
        "tree.html",
        filename=filename,
        tree=tree,
        result_id=record["id"]
    )


# =========================================================
# 13. HISTORY PAGE
# =========================================================

@app.route("/history")
@login_required
def history():

    connection = get_db_connection()

    try:

        results = connection.execute(
            """
            SELECT
                id,
                input_file AS filename,
                output_file,
                status,
                message,
                processed_at
            FROM processing_history
            WHERE user_id = ?
            ORDER BY id DESC
            """,
            (get_current_user_id(),)
        ).fetchall()

        total = len(results)

        success = sum(
            1 for item in results
            if item["status"] == "SUCCESS"
        )

        failed = sum(
            1 for item in results
            if item["status"] == "FAILED"
        )

    finally:
        connection.close()

    return render_template(
        "history.html",
        results=results,
        total=total,
        success=success,
        failed=failed
    )


# =========================================================
# 14. XPATH ADVANCED SEARCH
# =========================================================

@app.route("/xpath-search", methods=["GET", "POST"])
@login_required
def xpath_search():

    results = []
    error = None
    selected_choice = "1"
    search_value = ""

    if request.method == "POST":

        selected_choice = request.form.get("search_type", "1")
        search_value = request.form.get("search_value", "").strip()

        results, error = search_xml_files(
            INPUT_FOLDER,
            selected_choice,
            search_value
        )

    return render_template(
        "xpath_search.html",
        results=results,
        error=error,
        selected_choice=selected_choice,
        search_value=search_value
    )


# =========================================================
# 15. XSLT TRANSFORMATION PAGE
# =========================================================

@app.route("/xslt-transformation", methods=["GET", "POST"])
@login_required
def xslt_transformation():

    error = None
    filename = None
    output_filename = None
    transformed_xml = None
    output_format = "xml"

    if request.method == "POST":

        uploaded_file = request.files.get("xml_file")

        output_format = request.form.get(
            "output_format", "xml"
        ).lower().strip()

        allowed_formats = {
            "html", "xml", "json", "csv", "txt", "pdf"
        }

        if not uploaded_file or not uploaded_file.filename:

            error = "Please select an XML file."

        elif not allowed_file(uploaded_file.filename):

            error = "Only XML files are allowed."

        elif output_format not in allowed_formats:

            error = "Please select a valid output format."

        else:

            filename = secure_filename(uploaded_file.filename)

            if not filename:

                error = "Invalid filename."

            else:

                try:

                    with tempfile.TemporaryDirectory() as temp_dir:

                        temp_path = Path(temp_dir) / filename

                        uploaded_file.save(str(temp_path))

                        if not temp_path.is_file():
                            raise OSError("Uploaded XML file could not be saved.")

                        parser = create_safe_xml_parser()

                        xml_document = etree.parse(
                            str(temp_path),
                            parser
                        )

                        root = xml_document.getroot()

                        safe_stem = secure_filename(
                            Path(filename).stem
                        ) or "xml_output"

                        output_filename = (
                            f"xslt_{get_current_user_id()}_"
                            f"{uuid.uuid4().hex}_"
                            f"{safe_stem}_transformed."
                            f"{output_format}"
                        )

                        output_path = OUTPUT_FOLDER / output_filename

                        # ---------------------------------------------
                        # XML TO XML
                        # ---------------------------------------------

                        if output_format == "xml":

                            if not XSLT_FILE.is_file():

                                raise FileNotFoundError(
                                    "XSLT stylesheet not found. "
                                    "Check transformations/employee_transform.xslt."
                                )

                            xslt_document = etree.parse(
                                str(XSLT_FILE),
                                create_safe_xml_parser()
                            )

                            transformer = etree.XSLT(xslt_document)

                            result = transformer(xml_document)

                            result.write(
                                str(output_path),
                                encoding="UTF-8",
                                xml_declaration=True,
                                pretty_print=True
                            )

                            transformed_xml = etree.tostring(
                                result,
                                encoding="unicode",
                                pretty_print=True
                            )

                        # ---------------------------------------------
                        # XML TO JSON
                        # ---------------------------------------------

                        elif output_format == "json":

                            def xml_to_dict(element):

                                data = {}

                                for key, value in element.attrib.items():
                                    data["@" + key] = value

                                text_value = (
                                    element.text or ""
                                ).strip()

                                if text_value:
                                    data["#text"] = text_value

                                for child in element:

                                    child_data = xml_to_dict(child)

                                    if child.tag in data:

                                        if not isinstance(data[child.tag], list):
                                            data[child.tag] = [data[child.tag]]

                                        data[child.tag].append(child_data)

                                    else:

                                        data[child.tag] = child_data

                                if not data:
                                    return (element.text or "").strip()

                                return data

                            json_data = {
                                root.tag: xml_to_dict(root)
                            }

                            transformed_xml = json.dumps(
                                json_data,
                                indent=4,
                                ensure_ascii=False
                            )

                            output_path.write_text(
                                transformed_xml,
                                encoding="utf-8"
                            )

                        # ---------------------------------------------
                        # XML TO CSV
                        # ---------------------------------------------

                        elif output_format == "csv":

                            def flatten_element(element, prefix=""):

                                values = {}

                                for key, value in element.attrib.items():

                                    attribute_key = (
                                        f"{prefix}.@{key}"
                                        if prefix
                                        else f"@{key}"
                                    )

                                    values[attribute_key] = value

                                children = list(element)

                                if not children:

                                    values[prefix or element.tag] = (
                                        element.text or ""
                                    ).strip()

                                    return values

                                for child in children:

                                    child_prefix = (
                                        f"{prefix}.{child.tag}"
                                        if prefix
                                        else child.tag
                                    )

                                    child_values = flatten_element(
                                        child,
                                        child_prefix
                                    )

                                    values.update(child_values)

                                return values

                            children = list(root)

                            if children and any(list(child) for child in children):

                                records = [
                                    flatten_element(child)
                                    for child in children
                                ]

                            else:

                                records = [flatten_element(root)]

                            fieldnames = list(dict.fromkeys(
                                key
                                for record in records
                                for key in record.keys()
                            ))

                            csv_buffer = io.StringIO(newline="")

                            if fieldnames:

                                writer = csv.DictWriter(
                                    csv_buffer,
                                    fieldnames=fieldnames,
                                    extrasaction="ignore"
                                )

                                writer.writeheader()
                                writer.writerows(records)

                            transformed_xml = csv_buffer.getvalue()

                            output_path.write_text(
                                transformed_xml,
                                encoding="utf-8-sig"
                            )

                        # ---------------------------------------------
                        # XML TO TXT
                        # ---------------------------------------------

                        elif output_format == "txt":

                            text_lines = []

                            for element in root.iter():

                                element_text = (
                                    element.text or ""
                                ).strip()

                                if element_text:

                                    text_lines.append(
                                        f"{element.tag}: {element_text}"
                                    )

                            transformed_xml = "\n".join(text_lines)

                            output_path.write_text(
                                transformed_xml,
                                encoding="utf-8"
                            )

                        # ---------------------------------------------
                        # XML TO HTML
                        # ---------------------------------------------

                        elif output_format == "html":

                            rows = []

                            def collect_html_rows(element, prefix=""):

                                for key, value in element.attrib.items():

                                    attribute_label = (
                                        f"{prefix} / @{key}"
                                        if prefix
                                        else f"@{key}"
                                    )

                                    rows.append(
                                        "<tr><th>"
                                        + html.escape(attribute_label)
                                        + "</th><td>"
                                        + html.escape(str(value))
                                        + "</td></tr>"
                                    )

                                children = list(element)

                                if not children:

                                    label = prefix or element.tag

                                    value = (
                                        element.text or ""
                                    ).strip()

                                    rows.append(
                                        "<tr><th>"
                                        + html.escape(label)
                                        + "</th><td>"
                                        + html.escape(value)
                                        + "</td></tr>"
                                    )

                                    return

                                for child in children:

                                    label = (
                                        f"{prefix} / {child.tag}"
                                        if prefix
                                        else child.tag
                                    )

                                    collect_html_rows(child, label)

                            collect_html_rows(root)

                            html_output = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>XML Transformation Result</title>
<style>
body {
    font-family: Arial, sans-serif;
    margin: 35px;
    background: #f4f7fb;
    color: #24364b;
}
h1 {
    color: #173c68;
}
table {
    width: 100%;
    border-collapse: collapse;
    background: white;
}
th, td {
    padding: 12px;
    border: 1px solid #ddd;
    text-align: left;
    overflow-wrap: anywhere;
}
th {
    background: #173c68;
    color: white;
}
</style>
</head>
<body>
<h1>XML Transformation Result</h1>
<table>
<tr><th>Element</th><th>Value</th></tr>
""" + "\n".join(rows) + """
</table>
</body>
</html>"""

                            transformed_xml = html_output

                            output_path.write_text(
                                transformed_xml,
                                encoding="utf-8"
                            )

                        # ---------------------------------------------
                        # XML TO PDF - PROFESSIONAL REPORT
                        # ---------------------------------------------

                        elif output_format == "pdf":

                            try:

                                from reportlab.platypus import (
                                    SimpleDocTemplate,
                                    Paragraph,
                                    Spacer,
                                    Table,
                                    TableStyle
                                )

                                from reportlab.lib import colors
                                from reportlab.lib.styles import (
                                    getSampleStyleSheet,
                                    ParagraphStyle
                                )

                                from reportlab.lib.enums import TA_CENTER
                                from reportlab.lib.pagesizes import A4
                                from reportlab.lib.units import mm
                                from xml.sax.saxutils import escape

                            except ImportError as import_error:

                                raise ImportError(
                                    "PDF support requires ReportLab. "
                                    "Run: pip install reportlab"
                                ) from import_error

                            # Create PDF document

                            pdf_document = SimpleDocTemplate(
                                str(output_path),
                                pagesize=A4,
                                rightMargin=18 * mm,
                                leftMargin=18 * mm,
                                topMargin=20 * mm,
                                bottomMargin=20 * mm
                            )

                            styles = getSampleStyleSheet()

                            # PDF title style

                            title_style = ParagraphStyle(
                                "XMLFlowTitle",
                                parent=styles["Title"],
                                fontName="Helvetica-Bold",
                                fontSize=23,
                                leading=28,
                                textColor=colors.HexColor("#173C68"),
                                alignment=TA_CENTER,
                                spaceAfter=6
                            )

                            subtitle_style = ParagraphStyle(
                                "XMLFlowSubtitle",
                                parent=styles["Normal"],
                                fontSize=11,
                                leading=15,
                                textColor=colors.HexColor("#64748B"),
                                alignment=TA_CENTER,
                                spaceAfter=18
                            )

                            cell_style = ParagraphStyle(
                                "XMLFlowCell",
                                parent=styles["Normal"],
                                fontName="Helvetica",
                                fontSize=10,
                                leading=14,
                                textColor=colors.HexColor("#24364B"),
                                wordWrap="CJK"
                            )

                            header_style = ParagraphStyle(
                                "XMLFlowHeader",
                                parent=cell_style,
                                fontName="Helvetica-Bold",
                                textColor=colors.white
                            )

                            section_style = ParagraphStyle(
                                "XMLFlowSection",
                                parent=styles["Heading2"],
                                fontName="Helvetica-Bold",
                                fontSize=14,
                                textColor=colors.HexColor("#173C68"),
                                spaceBefore=8,
                                spaceAfter=10
                            )

                            # Extract XML elements into table rows.
                            # Nested XML elements are also supported.

                            employee_data = [
                                [
                                    Paragraph("Employee Field", header_style),
                                    Paragraph("Details", header_style)
                                ]
                            ]

                            def collect_pdf_rows(element, prefix=""):

                                element_name = (
                                    f"{prefix} / {element.tag}"
                                    if prefix
                                    else element.tag
                                )

                                # Add XML attributes as rows.

                                for key, value in element.attrib.items():

                                    employee_data.append([
                                        Paragraph(
                                            escape(f"{element_name} / @{key}"),
                                            cell_style
                                        ),
                                        Paragraph(
                                            escape(str(value)),
                                            cell_style
                                        )
                                    ])

                                children = list(element)

                                if children:

                                    for child in children:
                                        collect_pdf_rows(
                                            child,
                                            element_name
                                        )

                                else:

                                    value = (
                                        element.text or ""
                                    ).strip()

                                    employee_data.append([
                                        Paragraph(
                                            escape(element_name),
                                            cell_style
                                        ),
                                        Paragraph(
                                            escape(value) if value else "—",
                                            cell_style
                                        )
                                    ])

                            # For employee XML, show direct fields
                            # without repeating the Employee root name.

                            root_children = list(root)

                            if root_children:

                                for child in root_children:
                                    collect_pdf_rows(child)

                            else:

                                collect_pdf_rows(root)

                            # Build report content.

                            pdf_content = []

                            pdf_content.append(
                                Paragraph("XMLFlow", title_style)
                            )

                            pdf_content.append(
                                Paragraph(
                                    "Employee Details Report",
                                    subtitle_style
                                )
                            )

                            pdf_content.append(
                                Paragraph(
                                    "<b>Input File:</b> "
                                    + escape(filename),
                                    cell_style
                                )
                            )

                            pdf_content.append(Spacer(1, 18))

                            pdf_content.append(
                                Paragraph(
                                    "Employee Information",
                                    section_style
                                )
                            )

                            pdf_content.append(Spacer(1, 5))

                            # Create formatted table.

                            employee_table = Table(
                                employee_data,
                                colWidths=[55 * mm, 119 * mm],
                                repeatRows=1,
                                hAlign="LEFT"
                            )

                            employee_table.setStyle(
                                TableStyle([
                                    (
                                        "BACKGROUND",
                                        (0, 0),
                                        (-1, 0),
                                        colors.HexColor("#173C68")
                                    ),
                                    (
                                        "TEXTCOLOR",
                                        (0, 0),
                                        (-1, 0),
                                        colors.white
                                    ),
                                    (
                                        "GRID",
                                        (0, 0),
                                        (-1, -1),
                                        0.5,
                                        colors.HexColor("#CBD5E1")
                                    ),
                                    (
                                        "BACKGROUND",
                                        (0, 1),
                                        (-1, -1),
                                        colors.HexColor("#F1F5F9")
                                    ),
                                    (
                                        "VALIGN",
                                        (0, 0),
                                        (-1, -1),
                                        "MIDDLE"
                                    ),
                                    (
                                        "LEFTPADDING",
                                        (0, 0),
                                        (-1, -1),
                                        10
                                    ),
                                    (
                                        "RIGHTPADDING",
                                        (0, 0),
                                        (-1, -1),
                                        10
                                    ),
                                    (
                                        "TOPPADDING",
                                        (0, 0),
                                        (-1, -1),
                                        9
                                    ),
                                    (
                                        "BOTTOMPADDING",
                                        (0, 0),
                                        (-1, -1),
                                        9
                                    )
                                ])
                            )

                            pdf_content.append(employee_table)

                            pdf_content.append(Spacer(1, 25))

                            generated_time = datetime.now().strftime(
                                "%d-%m-%Y %H:%M:%S"
                            )

                            pdf_content.append(
                                Paragraph(
                                    "<b>Generated On:</b> "
                                    + generated_time,
                                    cell_style
                                )
                            )

                            pdf_content.append(Spacer(1, 25))

                            pdf_content.append(
                                Paragraph(
                                    "Generated by XMLFlow Analytics Dashboard",
                                    subtitle_style
                                )
                            )

                            # Generate PDF.

                            pdf_document.build(pdf_content)

                            transformed_xml = (
                                "Professional PDF report generated successfully."
                            )

                        # ---------------------------------------------
                        # CHECK GENERATED OUTPUT
                        # ---------------------------------------------

                        if not output_path.is_file():

                            raise OSError(
                                "Output file was not generated."
                            )

                        if output_path.stat().st_size == 0:

                            raise OSError(
                                "Generated output file is empty."
                            )
                                                # ---------------------------------------------
                        # SAVE XSLT CONVERSION IN PROCESSING HISTORY
                        # ---------------------------------------------

                        connection = get_db_connection()

                        try:
                            connection.execute(
                                """
                                INSERT INTO processing_history
                                (user_id, input_file, output_file, status, message)
                                VALUES (?, ?, ?, ?, ?)
                                """,
                                (
                                    get_current_user_id(),
                                    filename,
                                    output_filename,
                                    "SUCCESS",
                                    f"XSLT conversion from XML to {output_format.upper()} completed successfully."
                                )
                            )

                            connection.commit()

                        finally:
                            connection.close()

                except ImportError as exc:

                    error = str(exc)
                    transformed_xml = None
                    output_filename = None

                except (
                    etree.XMLSyntaxError,
                    etree.XSLTError,
                    OSError,
                    ValueError,
                    TypeError
                ) as exc:

                    error = f"Transformation failed: {exc}"
                    transformed_xml = None
                    output_filename = None

                except Exception as exc:

                    error = f"Unexpected transformation error: {exc}"
                    transformed_xml = None
                    output_filename = None

    return render_template(
        "xslt_transformation.html",
        error=error,
        filename=filename,
        output_filename=output_filename,
        transformed_xml=transformed_xml,
        output_format=output_format,
        is_pdf=(output_format == "pdf"),
        preview_url=(
            url_for("xslt_preview", filename=output_filename)
            if output_filename and output_format == "pdf"
            else None
        ),
        download_url=(
            url_for("xslt_download", filename=output_filename)
            if output_filename
            else None
        )
    )


# =========================================================
# 16. XSLT PDF PREVIEW
# =========================================================

@app.route("/xslt-preview/<filename>")
@login_required
def xslt_preview(filename):

    output_path = get_user_xslt_output(
        filename,
        ".pdf"
    )

    return send_from_directory(
        str(OUTPUT_FOLDER),
        output_path.name,
        mimetype="application/pdf",
        as_attachment=False
    )


# =========================================================
# 17. XSLT OUTPUT DOWNLOAD
# =========================================================

@app.route("/xslt-download/<filename>")
@login_required
def xslt_download(filename):

    output_path = get_user_xslt_output(filename)

    return send_from_directory(
        str(OUTPUT_FOLDER),
        output_path.name,
        as_attachment=True,
        download_name=output_path.name
    )


# =========================================================
# 18. XML COMPARISON
# =========================================================

@app.route("/compare-xml", methods=["GET", "POST"])
@login_required
def xml_comparison():

    differences = []
    error = None
    submitted = False
    old_filename = ""
    new_filename = ""

    if request.method == "POST":

        submitted = True

        old_file = request.files.get("old_file")
        new_file = request.files.get("new_file")

        if not old_file or not new_file:

            error = "Please select both XML files."

        elif not old_file.filename or not new_file.filename:

            error = "Please select both XML files."

        elif (
            not allowed_file(old_file.filename)
            or not allowed_file(new_file.filename)
        ):

            error = "Only XML files are allowed."

        else:

            old_filename = secure_filename(old_file.filename)
            new_filename = secure_filename(new_file.filename)

            if not old_filename or not new_filename:

                error = "Invalid filename."

            else:

                try:

                    with tempfile.TemporaryDirectory() as temp_dir:

                        old_path = Path(temp_dir) / "old.xml"
                        new_path = Path(temp_dir) / "new.xml"

                        old_file.save(str(old_path))
                        new_file.save(str(new_path))

                        differences = compare_xml_files(
                            old_path,
                            new_path
                        )

                except (
                    etree.XMLSyntaxError,
                    OSError,
                    ValueError
                ) as exc:

                    error = f"Unable to compare XML files: {exc}"

    return render_template(
        "xml_comparison.html",
        differences=differences,
        error=error,
        submitted=submitted,
        old_filename=old_filename,
        new_filename=new_filename
    )


# =========================================================
# 19. DTD AND XSD VALIDATION
# =========================================================

@app.route("/dtd-xsd-validation", methods=["GET", "POST"])
@login_required
def dtd_xsd_validation():

    results = []
    error = None
    filename = None

    if request.method == "POST":

        uploaded_file = request.files.get("xml_file")
        dtd_file = request.files.get("dtd_file")
        xsd_file = request.files.get("xsd_file")

        if not uploaded_file or uploaded_file.filename == "":
            error = "Please select an XML file."

        elif not allowed_file(uploaded_file.filename):
            error = "Only XML files are allowed."

        else:

            filename = secure_filename(uploaded_file.filename)

            if not filename:
                error = "Invalid XML filename."

            elif dtd_file and dtd_file.filename and not dtd_file.filename.lower().endswith(".dtd"):
                error = "Please upload a valid DTD file."

            elif xsd_file and xsd_file.filename and not xsd_file.filename.lower().endswith(".xsd"):
                error = "Please upload a valid XSD file."

            else:

                try:

                    with tempfile.TemporaryDirectory() as temp_dir:

                        temp_path = Path(temp_dir)

                        xml_path = temp_path / filename

                        uploaded_file.save(str(xml_path))

                        # Parse XML first
                        document = etree.parse(
                            str(xml_path),
                            create_safe_xml_parser()
                        )

                        # DTD VALIDATION

                        if dtd_file and dtd_file.filename:

                            try:

                                dtd_path = temp_path / secure_filename(
                                    dtd_file.filename
                                )

                                if not dtd_path.name:
                                    raise ValueError("Invalid DTD filename.")

                                dtd_file.save(str(dtd_path))

                                dtd = etree.DTD(str(dtd_path))

                                if dtd.validate(document):

                                    results.append({
                                        "name": "DTD Validation",
                                        "status": "Success",
                                        "message": "XML file is valid according to the uploaded DTD schema."
                                    })

                                else:

                                    results.append({
                                        "name": "DTD Validation",
                                        "status": "Failed",
                                        "message": str(dtd.error_log)
                                    })

                            except (etree.LxmlError, OSError, ValueError) as exc:

                                results.append({
                                    "name": "DTD Validation",
                                    "status": "Failed",
                                    "message": str(exc)
                                })

                        else:

                            results.append({
                                "name": "DTD Validation",
                                "status": "Skipped",
                                "message": "No DTD schema uploaded. DTD validation was not performed."
                            })

                        # XSD VALIDATION

                        if xsd_file and xsd_file.filename:

                            try:

                                xsd_path = temp_path / secure_filename(
                                    xsd_file.filename
                                )

                                if not xsd_path.name:
                                    raise ValueError("Invalid XSD filename.")

                                xsd_file.save(str(xsd_path))

                                schema_doc = etree.parse(
                                    str(xsd_path),
                                    create_safe_xml_parser()
                                )

                                schema = etree.XMLSchema(schema_doc)

                                if schema.validate(document):

                                    results.append({
                                        "name": "XSD Validation",
                                        "status": "Success",
                                        "message": "XML file is valid according to the uploaded XSD schema."
                                    })

                                else:

                                    results.append({
                                        "name": "XSD Validation",
                                        "status": "Failed",
                                        "message": str(schema.error_log)
                                    })

                            except (etree.LxmlError, OSError, ValueError) as exc:

                                results.append({
                                    "name": "XSD Validation",
                                    "status": "Failed",
                                    "message": str(exc)
                                })

                        else:

                            results.append({
                                "name": "XSD Validation",
                                "status": "Skipped",
                                "message": "No XSD schema uploaded. XSD validation was not performed."
                            })

                except (
                    etree.LxmlError,
                    OSError,
                    ValueError
                ) as exc:

                    error = f"Unable to process XML file: {exc}"

    return render_template(
        "validation.html",
        results=results,
        error=error,
        filename=filename
    )

# =========================================================
# 20. SETTINGS PAGE
# =========================================================

@app.route("/settings")
@login_required
def settings():

    return render_template("settings.html")


# =========================================================
# 21. HELP PAGE
# =========================================================

@app.route("/help")
@login_required
def help_page():

    return render_template("help.html")


# =========================================================
# 22. PROCESS ALL XML FILES
# =========================================================

@app.route("/process")
@login_required
def process():

    connection = get_db_connection()

    try:

        records = connection.execute(
            """
            SELECT DISTINCT input_file
            FROM processing_history
            WHERE user_id = ?
            """,
            (get_current_user_id(),)
        ).fetchall()

        xml_files = [
            record["input_file"]
            for record in records
            if record["input_file"]
            and (INPUT_FOLDER / record["input_file"]).is_file()
        ]

    finally:
        connection.close()

    if not xml_files:

        flash(
            "No XML files found in your input history.",
            "warning"
        )

        return redirect(url_for("index"))

    results, total, success, failed = process_xml_files()

    flash(
        f"Processing completed. Total: {total}, "
        f"Successful: {success}, Failed: {failed}",
        "info"
    )

    return redirect(url_for("history"))


# =========================================================
# 23. VIEW CONVERTED XML
# =========================================================

@app.route("/view/<filename>")
@login_required
def view_output(filename):

    safe_filename = secure_filename(filename)

    if safe_filename != filename:
        abort(404)

    connection = get_db_connection()

    try:

        record = connection.execute(
            """
            SELECT id
            FROM processing_history
            WHERE user_id = ? AND output_file = ?
            ORDER BY id DESC
            LIMIT 1
            """,
            (get_current_user_id(), filename)
        ).fetchone()

    finally:
        connection.close()

    if record is None:
        abort(404)

    file_path = OUTPUT_FOLDER / filename

    if not file_path.is_file():
        abort(404)

    return send_from_directory(
        str(OUTPUT_FOLDER),
        filename,
        mimetype="application/xml",
        as_attachment=False
    )


# =========================================================
# 24. DOWNLOAD CONVERTED XML
# =========================================================

@app.route("/download/<filename>")
@login_required
def download_output(filename):

    safe_filename = secure_filename(filename)

    if safe_filename != filename:
        abort(404)

    connection = get_db_connection()

    try:

        record = connection.execute(
            """
            SELECT id
            FROM processing_history
            WHERE user_id = ? AND output_file = ?
            ORDER BY id DESC
            LIMIT 1
            """,
            (get_current_user_id(), filename)
        ).fetchone()

    finally:
        connection.close()

    if record is None:
        abort(404)

    file_path = OUTPUT_FOLDER / filename

    if not file_path.is_file():
        abort(404)

    return send_from_directory(
        str(OUTPUT_FOLDER),
        filename,
        as_attachment=True
    )


# =========================================================
# 25. DOWNLOAD PROCESSING REPORT
# =========================================================

@app.route("/download-report")
@login_required
def download_latest_report():

    connection = get_db_connection()

    try:

        record = connection.execute(
            """
            SELECT id
            FROM processing_history
            WHERE user_id = ?
            ORDER BY id DESC
            LIMIT 1
            """,
            (get_current_user_id(),)
        ).fetchone()

    finally:
        connection.close()

    if record is None:

        flash(
            "No processing report is available.",
            "warning"
        )

        return redirect(url_for("history"))

    return redirect(
        url_for(
            "download_report",
            result_id=record["id"]
        )
    )


@app.route("/download-report/<int:result_id>")
@login_required
def download_report(result_id):

    record = get_history_record(result_id)

    if record is None:
        abort(404)

    report_filename = f"report_{result_id}.txt"

    report_path = REPORT_FOLDER / report_filename

    if not report_path.is_file():
        abort(404)

    return send_from_directory(
        str(REPORT_FOLDER),
        report_filename,
        as_attachment=True
    )

# =========================================================
# REPORTS PAGE
# =========================================================

@app.route("/reports")
@login_required
def reports():

    connection = get_db_connection()

    try:
        records = connection.execute(
            """
            SELECT
                id,
                input_file,
                output_file,
                status,
                message,
                processed_at
            FROM processing_history
            WHERE user_id = ?
            ORDER BY id DESC
            """,
            (get_current_user_id(),)
        ).fetchall()

        report_records = []

        for record in records:

            item = dict(record)

            report_filename = f"report_{item['id']}.txt"

            item["has_report"] = (
                (REPORT_FOLDER / report_filename).is_file()
            )

            report_records.append(item)

    finally:
        connection.close()

    return render_template(
        "reports.html",
        reports=report_records
    )

# =========================================================
# 26. SIGNUP
# =========================================================

@app.route("/signup", methods=["GET", "POST"])
def signup():

    if request.method == "POST":

        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")

        if not name or not email or not password:

            flash(
                "Please fill in all required fields.",
                "danger"
            )

            return redirect(url_for("signup"))

        if confirm_password and password != confirm_password:

            flash(
                "Passwords do not match.",
                "danger"
            )

            return redirect(url_for("signup"))

        if len(password) < 6:

            flash(
                "Password must contain at least 6 characters.",
                "danger"
            )

            return redirect(url_for("signup"))

        connection = get_db_connection()

        try:

            existing_user = connection.execute(
                "SELECT id FROM users WHERE email = ?",
                (email,)
            ).fetchone()

            if existing_user:

                flash(
                    "An account with this email already exists.",
                    "danger"
                )

                return redirect(url_for("signup"))

            password_hash = generate_password_hash(password)

            connection.execute(
                """
                INSERT INTO users (name, email, password_hash)
                VALUES (?, ?, ?)
                """,
                (name, email, password_hash)
            )

            connection.commit()

            flash(
                "Account created successfully. Please login.",
                "success"
            )

            return redirect(url_for("login"))

        finally:
            connection.close()

    return render_template("signup.html")


# =========================================================
# 27. LOGIN
# =========================================================

@app.route("/login", methods=["GET", "POST"])
def login():

    if request.method == "POST":

        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        connection = get_db_connection()

        try:

            user = connection.execute(
                "SELECT * FROM users WHERE email = ?",
                (email,)
            ).fetchone()

        finally:
            connection.close()

        if user and check_password_hash(
            user["password_hash"],
            password
        ):

            session.clear()

            session["user_id"] = user["id"]
            session["user_name"] = user["name"]

            flash(
                "Login successful. Welcome to XMLFlow!",
                "success"
            )

            return redirect(url_for("index"))

        flash(
            "Invalid email or password.",
            "danger"
        )

        return redirect(url_for("login"))

    return render_template("login.html")


# =========================================================
# 28. LOGOUT
# =========================================================

@app.route("/logout")
def logout():

    session.clear()

    flash(
        "You have been logged out.",
        "info"
    )

    return redirect(url_for("login"))


# =========================================================
# 29. FILE SIZE ERROR
# =========================================================

@app.errorhandler(413)
def file_too_large(error):

    flash(
        "File is too large. Maximum upload size is 10 MB.",
        "danger"
    )

    return redirect(url_for("upload"))


# =========================================================
# 30. RUN APPLICATION
# =========================================================

if __name__ == "__main__":

    app.run(debug=True)
