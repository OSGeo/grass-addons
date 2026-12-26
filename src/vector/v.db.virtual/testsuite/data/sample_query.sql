-- Author: 程梓粤 (Cheng Ziyue)
-- Affiliation: 赣南师范大学地理与环境规划学院 (College of Geography and Environmental Planning, Gannan Normal University)
-- Supervisor: 王德辉 (Wang Dehui)，副教授
-- Acknowledgments: The author gratefully acknowledges Associate Professor Dehui
-- Wang of Gannan Normal University for his guidance and support throughout this work.
-- NC sample dataset: hospitals with cross-map ZIP lookup
-- Run with: v.db.virtual input=hospitals,zipcodes_wake alias=h,z sqlfile=sample_query.sql
SELECT DISTINCT
    h.cat AS cat,
    h.NAME AS HOSPITAL,
    h.CITY,
    z.NAME AS ZIP_NAME,
    CAST(z.ZIPNUM AS INTEGER) AS ZIPNUM
FROM h
JOIN z
    ON CAST(h.ZIP AS INTEGER) = CAST(z.ZIPNUM AS INTEGER)
ORDER BY h.cat;
