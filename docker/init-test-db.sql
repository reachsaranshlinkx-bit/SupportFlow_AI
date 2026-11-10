-- SupportFlow AI — Local Database Initialization
-- This script runs once when the PostgreSQL container initializes an empty data volume.
-- It provisions the dedicated test database alongside the primary development database.

CREATE DATABASE supportflow_test;

