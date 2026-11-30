<?xml version="1.0" encoding="UTF-8"?>
<xsl:stylesheet
    version="1.0"
    xmlns:xsl="http://www.w3.org/1999/XSL/Transform">

    <xsl:output method="xml" indent="yes"/>

    <!-- Start transformation -->
    <xsl:template match="/">

        <EmployeeRecord>

            <EmployeeID>
                <xsl:value-of select="/Employee/EmpID"/>
            </EmployeeID>

            <FullName>
                <xsl:value-of select="/Employee/EmpName"/>
            </FullName>

            <Team>
                <xsl:value-of select="/Employee/Department"/>
            </Team>

            <MonthlySalary>
                <xsl:value-of select="/Employee/Salary"/>
            </MonthlySalary>

            <City>
                <xsl:value-of select="/Employee/Location"/>
            </City>

        </EmployeeRecord>

    </xsl:template>

</xsl:stylesheet>
