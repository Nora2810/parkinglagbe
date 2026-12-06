-- =====================================================================
--  ParkingLagbe?  -  XAMPP / MariaDB / MySQL database  (import this file only)
--
--  phpMyAdmin:  http://localhost/phpmyadmin  ->  Import  ->  Choose file
--               ->  parkinglagbe.sql  ->  Go
--  The file creates the database `parkinglagbe`, every table and demo data.
--  Re-importing is safe: it drops and rebuilds the tables.
--
--  All demo booking dates are RELATIVE to the moment you import (NOW()),
--  so there are always upcoming / started / cancelled bookings to try.
--
--  Logins:  host@parkinglagbe.com       / Host@1234
--           attendant@parkinglagbe.com  / Attendant@1234
--           driver@parkinglagbe.com     / Driver@1234   (main demo driver)
--           other.driver@parkinglagbe.com / Driver@1234
-- =====================================================================

SET NAMES utf8mb4;
SET FOREIGN_KEY_CHECKS = 0;
SET SQL_MODE = 'NO_AUTO_VALUE_ON_ZERO';

CREATE DATABASE IF NOT EXISTS `parkinglagbe` DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci;
USE `parkinglagbe`;

DROP TABLE IF EXISTS `invoices`;
DROP TABLE IF EXISTS `payments`;
DROP TABLE IF EXISTS `violations`;
DROP TABLE IF EXISTS `parking_sessions`;
DROP TABLE IF EXISTS `bookings`;
DROP TABLE IF EXISTS `system_settings`;
DROP TABLE IF EXISTS `rates`;
DROP TABLE IF EXISTS `vouchers`;
DROP TABLE IF EXISTS `slots`;
DROP TABLE IF EXISTS `vehicles`;
DROP TABLE IF EXISTS `users`;
DROP TABLE IF EXISTS `gates`;
DROP TABLE IF EXISTS `alembic_version`;

-- ---------------------------------------------------------------- schema
CREATE TABLE `alembic_version` (
  `version_num` varchar(32) NOT NULL,
  PRIMARY KEY (`version_num`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;

CREATE TABLE `gates` (
  `id` int(11) NOT NULL AUTO_INCREMENT,
  `name` varchar(50) NOT NULL,
  `is_active` tinyint(1) NOT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `name` (`name`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;

CREATE TABLE `users` (
  `id` int(11) NOT NULL AUTO_INCREMENT,
  `name` varchar(100) NOT NULL,
  `email` varchar(150) NOT NULL,
  `phone` varchar(20) NOT NULL,
  `password_hash` varchar(255) NOT NULL,
  `role` varchar(20) NOT NULL,
  `is_active` tinyint(1) NOT NULL,
  `gate_id` int(11) DEFAULT NULL,
  `created_at` datetime NOT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `ix_users_email` (`email`),
  KEY `gate_id` (`gate_id`),
  CONSTRAINT `users_ibfk_1` FOREIGN KEY (`gate_id`) REFERENCES `gates` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;

CREATE TABLE `vehicles` (
  `id` int(11) NOT NULL AUTO_INCREMENT,
  `owner_id` int(11) NOT NULL,
  `plate_number` varchar(30) NOT NULL,
  `vehicle_type` varchar(20) NOT NULL,
  `created_at` datetime NOT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `ix_vehicles_plate_number` (`plate_number`),
  KEY `ix_vehicles_owner_id` (`owner_id`),
  CONSTRAINT `vehicles_ibfk_1` FOREIGN KEY (`owner_id`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;

CREATE TABLE `slots` (
  `id` int(11) NOT NULL AUTO_INCREMENT,
  `slot_code` varchar(20) NOT NULL,
  `area` varchar(100) NOT NULL,
  `floor` varchar(10) NOT NULL,
  `road_no` varchar(30) DEFAULT NULL,
  `building_name` varchar(100) DEFAULT NULL,
  `slot_type` varchar(20) NOT NULL,
  `status` varchar(20) NOT NULL,
  `latitude` float DEFAULT NULL,
  `longitude` float DEFAULT NULL,
  `created_at` datetime NOT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `ix_slots_slot_code` (`slot_code`),
  KEY `ix_slots_area` (`area`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;

CREATE TABLE `vouchers` (
  `id` int(11) NOT NULL AUTO_INCREMENT,
  `code` varchar(30) NOT NULL,
  `discount_type` varchar(20) NOT NULL,
  `discount_value` float NOT NULL,
  `valid_from` datetime NOT NULL,
  `valid_to` datetime NOT NULL,
  `is_active` tinyint(1) NOT NULL,
  `vehicle_type` varchar(20) DEFAULT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `ix_vouchers_code` (`code`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;

CREATE TABLE `rates` (
  `id` int(11) NOT NULL AUTO_INCREMENT,
  `vehicle_type` varchar(20) NOT NULL,
  `slot_type` varchar(20) NOT NULL,
  `hourly_rate` float NOT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `vehicle_type` (`vehicle_type`,`slot_type`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;

CREATE TABLE `system_settings` (
  `key` varchar(50) NOT NULL,
  `value` varchar(100) NOT NULL,
  PRIMARY KEY (`key`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;

CREATE TABLE `bookings` (
  `id` int(11) NOT NULL AUTO_INCREMENT,
  `user_id` int(11) NOT NULL,
  `vehicle_id` int(11) NOT NULL,
  `slot_id` int(11) NOT NULL,
  `start_time` datetime NOT NULL,
  `end_time` datetime NOT NULL,
  `status` varchar(20) NOT NULL,
  `hourly_rate` float NOT NULL,
  `duration_hours` float NOT NULL,
  `estimated_fee` float NOT NULL,
  `voucher_id` int(11) DEFAULT NULL,
  `discount_amount` float NOT NULL,
  `total_amount` float NOT NULL,
  `refund_amount` float NOT NULL,
  `created_at` datetime NOT NULL,
  `cancelled_at` datetime DEFAULT NULL,
  PRIMARY KEY (`id`),
  KEY `voucher_id` (`voucher_id`),
  KEY `ix_bookings_end_time` (`end_time`),
  KEY `ix_bookings_slot_id` (`slot_id`),
  KEY `ix_bookings_start_time` (`start_time`),
  KEY `ix_bookings_user_id` (`user_id`),
  KEY `ix_bookings_vehicle_id` (`vehicle_id`),
  CONSTRAINT `bookings_ibfk_1` FOREIGN KEY (`slot_id`) REFERENCES `slots` (`id`),
  CONSTRAINT `bookings_ibfk_2` FOREIGN KEY (`user_id`) REFERENCES `users` (`id`),
  CONSTRAINT `bookings_ibfk_3` FOREIGN KEY (`vehicle_id`) REFERENCES `vehicles` (`id`),
  CONSTRAINT `bookings_ibfk_4` FOREIGN KEY (`voucher_id`) REFERENCES `vouchers` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;

CREATE TABLE `parking_sessions` (
  `id` int(11) NOT NULL AUTO_INCREMENT,
  `booking_id` int(11) NOT NULL,
  `vehicle_id` int(11) NOT NULL,
  `slot_id` int(11) NOT NULL,
  `entry_time` datetime NOT NULL,
  `exit_time` datetime DEFAULT NULL,
  `entry_gate_id` int(11) NOT NULL,
  `exit_gate_id` int(11) DEFAULT NULL,
  `status` varchar(20) NOT NULL,
  `entry_plate_image` varchar(255) DEFAULT NULL,
  `exit_plate_image` varchar(255) DEFAULT NULL,
  `is_overstay` tinyint(1) NOT NULL,
  PRIMARY KEY (`id`),
  KEY `entry_gate_id` (`entry_gate_id`),
  KEY `exit_gate_id` (`exit_gate_id`),
  KEY `ix_parking_sessions_booking_id` (`booking_id`),
  KEY `ix_parking_sessions_slot_id` (`slot_id`),
  KEY `ix_parking_sessions_vehicle_id` (`vehicle_id`),
  CONSTRAINT `parking_sessions_ibfk_1` FOREIGN KEY (`booking_id`) REFERENCES `bookings` (`id`),
  CONSTRAINT `parking_sessions_ibfk_2` FOREIGN KEY (`entry_gate_id`) REFERENCES `gates` (`id`),
  CONSTRAINT `parking_sessions_ibfk_3` FOREIGN KEY (`exit_gate_id`) REFERENCES `gates` (`id`),
  CONSTRAINT `parking_sessions_ibfk_4` FOREIGN KEY (`slot_id`) REFERENCES `slots` (`id`),
  CONSTRAINT `parking_sessions_ibfk_5` FOREIGN KEY (`vehicle_id`) REFERENCES `vehicles` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;

CREATE TABLE `violations` (
  `id` int(11) NOT NULL AUTO_INCREMENT,
  `session_id` int(11) NOT NULL,
  `vehicle_id` int(11) NOT NULL,
  `overstay_minutes` int(11) NOT NULL,
  `fine_amount` float NOT NULL,
  `status` varchar(20) NOT NULL,
  `waive_reason` varchar(255) DEFAULT NULL,
  `waived_by` int(11) DEFAULT NULL,
  `created_at` datetime NOT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `session_id` (`session_id`),
  KEY `waived_by` (`waived_by`),
  KEY `ix_violations_vehicle_id` (`vehicle_id`),
  CONSTRAINT `violations_ibfk_1` FOREIGN KEY (`session_id`) REFERENCES `parking_sessions` (`id`),
  CONSTRAINT `violations_ibfk_2` FOREIGN KEY (`vehicle_id`) REFERENCES `vehicles` (`id`),
  CONSTRAINT `violations_ibfk_3` FOREIGN KEY (`waived_by`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;

CREATE TABLE `payments` (
  `id` int(11) NOT NULL AUTO_INCREMENT,
  `user_id` int(11) NOT NULL,
  `booking_id` int(11) DEFAULT NULL,
  `violation_id` int(11) DEFAULT NULL,
  `amount` float NOT NULL,
  `method` varchar(20) NOT NULL,
  `status` varchar(20) NOT NULL,
  `transaction_id` varchar(100) DEFAULT NULL,
  `paid_at` datetime DEFAULT NULL,
  `created_at` datetime NOT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `transaction_id` (`transaction_id`),
  KEY `ix_payments_booking_id` (`booking_id`),
  KEY `ix_payments_user_id` (`user_id`),
  KEY `ix_payments_violation_id` (`violation_id`),
  CONSTRAINT `payments_ibfk_1` FOREIGN KEY (`booking_id`) REFERENCES `bookings` (`id`),
  CONSTRAINT `payments_ibfk_2` FOREIGN KEY (`user_id`) REFERENCES `users` (`id`),
  CONSTRAINT `payments_ibfk_3` FOREIGN KEY (`violation_id`) REFERENCES `violations` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;

CREATE TABLE `invoices` (
  `id` int(11) NOT NULL AUTO_INCREMENT,
  `invoice_number` varchar(30) NOT NULL,
  `payment_id` int(11) NOT NULL,
  `emailed_at` datetime DEFAULT NULL,
  `created_at` datetime NOT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `payment_id` (`payment_id`),
  UNIQUE KEY `ix_invoices_invoice_number` (`invoice_number`),
  CONSTRAINT `invoices_ibfk_1` FOREIGN KEY (`payment_id`) REFERENCES `payments` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;

-- ---------------------------------------------------------------- data
INSERT INTO `alembic_version` (`version_num`) VALUES
  ('0002');
INSERT INTO `gates` (`id`, `name`, `is_active`) VALUES
  (1, 'Gate A', 1),
  (2, 'Gate B', 1);
INSERT INTO `users` (`id`, `name`, `email`, `phone`, `password_hash`, `role`, `is_active`, `gate_id`, `created_at`) VALUES
  (1, 'Host Admin', 'host@parkinglagbe.com', '01700000001', '$2b$12$Bw0/VAPch7byIIwe6HFKpOV1O//pYvrqoPf9/ds64FodsUTjkX2bK', 'host', 1, NULL, UTC_TIMESTAMP()),
  (2, 'Gate A Attendant', 'attendant@parkinglagbe.com', '01700000002', '$2b$12$GyjSkG/Okk3wAexb.QTe4epI5dP9OYBO3he8ia4jU3q1tMSWnQ16m', 'attendant', 1, 1, UTC_TIMESTAMP()),
  (3, 'Demo Driver', 'driver@parkinglagbe.com', '01700000003', '$2b$12$xA7zKU3OcI2XEd0IKbGQ.OZoMKLxsTrfozKCgV7.0VtDW6kcCs8dq', 'driver', 1, NULL, UTC_TIMESTAMP()),
  (4, 'Other Driver', 'other.driver@parkinglagbe.com', '01700000009', '$2b$12$xA7zKU3OcI2XEd0IKbGQ.OZoMKLxsTrfozKCgV7.0VtDW6kcCs8dq', 'driver', 1, NULL, UTC_TIMESTAMP());
INSERT INTO `rates` (`id`, `vehicle_type`, `slot_type`, `hourly_rate`) VALUES
  (1, 'bike', 'standard', 20),
  (2, 'bike', 'electric', 30),
  (3, 'bike', 'handicap', 20),
  (4, 'car', 'standard', 50),
  (5, 'car', 'electric', 60),
  (6, 'car', 'handicap', 50),
  (7, 'electric', 'standard', 60),
  (8, 'electric', 'electric', 70),
  (9, 'electric', 'handicap', 60),
  (10, 'handicap', 'standard', 30),
  (11, 'handicap', 'electric', 40),
  (12, 'handicap', 'handicap', 30);
INSERT INTO `system_settings` (`key`, `value`) VALUES
  ('overstay_fine_rate', '100'),
  ('refund_period_minutes', '60');
INSERT INTO `slots` (`id`, `slot_code`, `area`, `floor`, `road_no`, `building_name`, `slot_type`, `status`, `latitude`, `longitude`, `created_at`) VALUES
  (1, 'D-101', 'Dhanmondi', 'B2', '06', 'Shubastu, House 12', 'car', 'active', 23.7461, 90.3742, UTC_TIMESTAMP()),
  (2, 'D-102', 'Dhanmondi', 'B2', '06', 'Shubastu, House 12', 'electric', 'active', 23.7461, 90.3742, UTC_TIMESTAMP()),
  (3, 'D-103', 'Dhanmondi', 'B1', '06', 'Shubastu, House 12', 'handicap', 'active', 23.7461, 90.3742, UTC_TIMESTAMP()),
  (4, 'G-201', 'Gulshan', '1', '11', 'Orchid Plaza', 'car', 'active', 23.7925, 90.4078, UTC_TIMESTAMP()),
  (5, 'G-202', 'Gulshan', '1', '11', 'Orchid Plaza', 'car', 'maintenance', 23.7925, 90.4078, UTC_TIMESTAMP()),
  (6, 'K-101', 'Kalabagan', 'G', '1', 'House 8', 'car', 'active', 23.7495, 90.3835, UTC_TIMESTAMP()),
  (7, 'K-102', 'Kalabagan', 'G', '1', 'House 8', 'bike', 'active', 23.7495, 90.3835, UTC_TIMESTAMP()),
  (8, 'L-101', 'Lalmatia', '1', '5', 'House 22', 'car', 'active', 23.756, 90.3685, UTC_TIMESTAMP()),
  (9, 'L-102', 'Lalmatia', '1', '5', 'House 22', 'electric', 'active', 23.756, 90.3685, UTC_TIMESTAMP()),
  (10, 'M-101', 'Mohammadpur', 'G', '3', 'House 14', 'car', 'active', 23.764, 90.359, UTC_TIMESTAMP()),
  (11, 'M-102', 'Mohammadpur', '2', '3', 'House 14', 'car', 'active', 23.764, 90.359, UTC_TIMESTAMP());
INSERT INTO `vehicles` (`id`, `owner_id`, `plate_number`, `vehicle_type`, `created_at`) VALUES
  (1, 3, 'DHAKA-METRO-GA-11-1234', 'car', UTC_TIMESTAMP()),
  (2, 3, 'DHAKA-METRO-HA-22-5678', 'bike', UTC_TIMESTAMP()),
  (3, 4, 'DHAKA-METRO-KA-33-9999', 'car', UTC_TIMESTAMP());
INSERT INTO `vouchers` (`id`, `code`, `discount_type`, `discount_value`, `valid_from`, `valid_to`, `is_active`, `vehicle_type`) VALUES
  (1, 'WELCOME10', 'percent', 10, NOW() - INTERVAL 1 YEAR, NOW() + INTERVAL 3 YEAR, 1, NULL);
INSERT INTO `bookings` (`id`, `user_id`, `vehicle_id`, `slot_id`, `start_time`, `end_time`, `status`, `hourly_rate`, `duration_hours`, `estimated_fee`, `voucher_id`, `discount_amount`, `total_amount`, `refund_amount`, `created_at`, `cancelled_at`) VALUES
  (1, 3, 1, 1, TIMESTAMP(CURDATE() + INTERVAL 1 DAY, '14:00:00'), TIMESTAMP(CURDATE() + INTERVAL 1 DAY, '14:00:00') + INTERVAL 120 MINUTE, 'confirmed', 50, 2, 100, 1, 10.0, 90.0, 0.0, UTC_TIMESTAMP() - INTERVAL 30 MINUTE, NULL),
  (2, 3, 1, 4, TIMESTAMP(CURDATE() + INTERVAL 2 DAY, '10:00:00'), TIMESTAMP(CURDATE() + INTERVAL 2 DAY, '10:00:00') + INTERVAL 120 MINUTE, 'confirmed', 50, 2, 100, NULL, 0.0, 100.0, 0.0, UTC_TIMESTAMP() - INTERVAL 10 MINUTE, NULL),
  (3, 3, 1, 6, TIMESTAMP(CURDATE() + INTERVAL 3 DAY, '16:00:00'), TIMESTAMP(CURDATE() + INTERVAL 3 DAY, '16:00:00') + INTERVAL 180 MINUTE, 'confirmed', 50, 3, 150, NULL, 0.0, 150.0, 0.0, UTC_TIMESTAMP() - INTERVAL 4320 MINUTE, NULL),
  (4, 3, 1, 4, TIMESTAMP(CURDATE() + INTERVAL 4 DAY, '09:00:00'), TIMESTAMP(CURDATE() + INTERVAL 4 DAY, '09:00:00') + INTERVAL 60 MINUTE, 'pending', 50, 1, 50, NULL, 0.0, 50.0, 0.0, UTC_TIMESTAMP() - INTERVAL 2 MINUTE, NULL),
  (5, 3, 1, 1, NOW() - INTERVAL 60 MINUTE, NOW() - INTERVAL 60 MINUTE + INTERVAL 120 MINUTE, 'confirmed', 50, 2, 100, NULL, 0.0, 100.0, 0.0, UTC_TIMESTAMP() - INTERVAL 1440 MINUTE, NULL),
  (6, 3, 1, 6, TIMESTAMP(CURDATE() + INTERVAL 5 DAY, '12:00:00'), TIMESTAMP(CURDATE() + INTERVAL 5 DAY, '12:00:00') + INTERVAL 120 MINUTE, 'cancelled', 50, 2, 100, NULL, 0.0, 100.0, 100.0, UTC_TIMESTAMP() - INTERVAL 300 MINUTE, UTC_TIMESTAMP() - INTERVAL 60 MINUTE),
  (7, 4, 3, 4, TIMESTAMP(CURDATE() + INTERVAL 2 DAY, '12:00:00'), TIMESTAMP(CURDATE() + INTERVAL 2 DAY, '12:00:00') + INTERVAL 120 MINUTE, 'confirmed', 50, 2, 100, NULL, 0.0, 100.0, 0.0, UTC_TIMESTAMP() - INTERVAL 1440 MINUTE, NULL),
  (8, 3, 1, 1, TIMESTAMP(CURDATE() - INTERVAL 150 DAY, '10:00:00'), TIMESTAMP(CURDATE() - INTERVAL 150 DAY, '10:00:00') + INTERVAL 180 MINUTE, 'confirmed', 50, 3, 150, NULL, 0.0, 150.0, 0.0, TIMESTAMP(CURDATE() - INTERVAL 151 DAY, '10:00:00'), NULL),
  (9, 3, 1, 4, TIMESTAMP(CURDATE() - INTERVAL 95 DAY, '18:00:00'), TIMESTAMP(CURDATE() - INTERVAL 95 DAY, '18:00:00') + INTERVAL 120 MINUTE, 'confirmed', 50, 2, 100, 1, 10.0, 90.0, 0.0, TIMESTAMP(CURDATE() - INTERVAL 96 DAY, '18:00:00'), NULL),
  (10, 3, 1, 1, TIMESTAMP(CURDATE() - INTERVAL 60 DAY, '09:00:00'), TIMESTAMP(CURDATE() - INTERVAL 60 DAY, '09:00:00') + INTERVAL 120 MINUTE, 'confirmed', 50, 2, 100, NULL, 0.0, 100.0, 0.0, TIMESTAMP(CURDATE() - INTERVAL 61 DAY, '09:00:00'), NULL),
  (11, 3, 1, 6, TIMESTAMP(CURDATE() - INTERVAL 33 DAY, '15:00:00'), TIMESTAMP(CURDATE() - INTERVAL 33 DAY, '15:00:00') + INTERVAL 240 MINUTE, 'confirmed', 50, 4, 200, NULL, 0.0, 200.0, 0.0, TIMESTAMP(CURDATE() - INTERVAL 34 DAY, '15:00:00'), NULL),
  (12, 3, 1, 1, TIMESTAMP(CURDATE() - INTERVAL 20 DAY, '11:00:00'), TIMESTAMP(CURDATE() - INTERVAL 20 DAY, '11:00:00') + INTERVAL 120 MINUTE, 'cancelled', 50, 2, 100, NULL, 0.0, 100.0, 100.0, TIMESTAMP(CURDATE() - INTERVAL 21 DAY, '11:00:00'), TIMESTAMP(CURDATE() - INTERVAL 20 DAY, '08:00:00')),
  (13, 3, 1, 8, TIMESTAMP(CURDATE() - INTERVAL 14 DAY, '10:00:00'), TIMESTAMP(CURDATE() - INTERVAL 14 DAY, '10:00:00') + INTERVAL 120 MINUTE, 'cancelled', 50, 2, 100, NULL, 0.0, 100.0, 0.0, TIMESTAMP(CURDATE() - INTERVAL 20 DAY, '10:00:00'), TIMESTAMP(CURDATE() - INTERVAL 14 DAY, '07:00:00')),
  (14, 3, 1, 4, TIMESTAMP(CURDATE() - INTERVAL 8 DAY, '13:00:00'), TIMESTAMP(CURDATE() - INTERVAL 8 DAY, '13:00:00') + INTERVAL 60 MINUTE, 'confirmed', 50, 1, 50, NULL, 0.0, 50.0, 0.0, TIMESTAMP(CURDATE() - INTERVAL 9 DAY, '13:00:00'), NULL),
  (15, 3, 2, 7, TIMESTAMP(CURDATE() - INTERVAL 45 DAY, '08:00:00'), TIMESTAMP(CURDATE() - INTERVAL 45 DAY, '08:00:00') + INTERVAL 120 MINUTE, 'confirmed', 20, 2, 40, NULL, 0.0, 40.0, 0.0, TIMESTAMP(CURDATE() - INTERVAL 46 DAY, '08:00:00'), NULL),
  (16, 3, 2, 7, TIMESTAMP(CURDATE() - INTERVAL 12 DAY, '17:00:00'), TIMESTAMP(CURDATE() - INTERVAL 12 DAY, '17:00:00') + INTERVAL 180 MINUTE, 'confirmed', 20, 3, 60, NULL, 0.0, 60.0, 0.0, TIMESTAMP(CURDATE() - INTERVAL 13 DAY, '17:00:00'), NULL);
INSERT INTO `parking_sessions` (`id`, `booking_id`, `vehicle_id`, `slot_id`, `entry_time`, `exit_time`, `entry_gate_id`, `exit_gate_id`, `status`, `entry_plate_image`, `exit_plate_image`, `is_overstay`) VALUES
  (1, 5, 1, 1, NOW() - INTERVAL 60 MINUTE, NULL, 1, NULL, 'active', NULL, NULL, 0),
  (2, 8, 1, 1, TIMESTAMP(CURDATE() - INTERVAL 150 DAY, '10:00:00'), TIMESTAMP(CURDATE() - INTERVAL 150 DAY, '10:00:00') + INTERVAL 180 MINUTE, 1, 1, 'completed', NULL, NULL, 0),
  (3, 9, 1, 4, TIMESTAMP(CURDATE() - INTERVAL 95 DAY, '18:00:00'), TIMESTAMP(CURDATE() - INTERVAL 95 DAY, '18:00:00') + INTERVAL 120 MINUTE, 1, 1, 'completed', NULL, NULL, 0),
  (4, 10, 1, 1, TIMESTAMP(CURDATE() - INTERVAL 60 DAY, '09:00:00'), TIMESTAMP(CURDATE() - INTERVAL 60 DAY, '09:00:00') + INTERVAL 120 MINUTE + INTERVAL 45 MINUTE, 1, 1, 'completed', NULL, NULL, 1),
  (5, 11, 1, 6, TIMESTAMP(CURDATE() - INTERVAL 33 DAY, '15:00:00'), TIMESTAMP(CURDATE() - INTERVAL 33 DAY, '15:00:00') + INTERVAL 240 MINUTE + INTERVAL 90 MINUTE, 1, 1, 'completed', NULL, NULL, 1),
  (6, 14, 1, 4, TIMESTAMP(CURDATE() - INTERVAL 8 DAY, '13:00:00'), TIMESTAMP(CURDATE() - INTERVAL 8 DAY, '13:00:00') + INTERVAL 60 MINUTE + INTERVAL 20 MINUTE, 1, 1, 'completed', NULL, NULL, 1),
  (7, 15, 2, 7, TIMESTAMP(CURDATE() - INTERVAL 45 DAY, '08:00:00'), TIMESTAMP(CURDATE() - INTERVAL 45 DAY, '08:00:00') + INTERVAL 120 MINUTE, 1, 1, 'completed', NULL, NULL, 0),
  (8, 16, 2, 7, TIMESTAMP(CURDATE() - INTERVAL 12 DAY, '17:00:00'), TIMESTAMP(CURDATE() - INTERVAL 12 DAY, '17:00:00') + INTERVAL 180 MINUTE, 1, 1, 'completed', NULL, NULL, 0);
INSERT INTO `violations` (`id`, `session_id`, `vehicle_id`, `overstay_minutes`, `fine_amount`, `status`, `waive_reason`, `waived_by`, `created_at`) VALUES
  (1, 4, 1, 45, 75.0, 'paid', NULL, NULL, TIMESTAMP(CURDATE() - INTERVAL 60 DAY, '09:00:00') + INTERVAL 120 MINUTE + INTERVAL 45 MINUTE),
  (2, 5, 1, 90, 150.0, 'pending', NULL, NULL, TIMESTAMP(CURDATE() - INTERVAL 33 DAY, '15:00:00') + INTERVAL 240 MINUTE + INTERVAL 90 MINUTE),
  (3, 6, 1, 20, 33.33, 'waived', 'Gate system delay', 1, TIMESTAMP(CURDATE() - INTERVAL 8 DAY, '13:00:00') + INTERVAL 60 MINUTE + INTERVAL 20 MINUTE);
INSERT INTO `payments` (`id`, `user_id`, `booking_id`, `violation_id`, `amount`, `method`, `status`, `transaction_id`, `paid_at`, `created_at`) VALUES
  (1, 3, 1, NULL, 90.0, 'online', 'paid', 'DEMO-BKG-0001', UTC_TIMESTAMP() - INTERVAL 30 MINUTE, UTC_TIMESTAMP() - INTERVAL 30 MINUTE),
  (2, 3, 2, NULL, 100.0, 'online', 'paid', 'DEMO-BKG-0002', UTC_TIMESTAMP() - INTERVAL 10 MINUTE, UTC_TIMESTAMP() - INTERVAL 10 MINUTE),
  (3, 3, 3, NULL, 150.0, 'online', 'paid', 'DEMO-BKG-0003', UTC_TIMESTAMP() - INTERVAL 4320 MINUTE, UTC_TIMESTAMP() - INTERVAL 4320 MINUTE),
  (4, 3, 4, NULL, 50.0, 'online', 'pending', 'DEMO-BKG-0004', NULL, UTC_TIMESTAMP() - INTERVAL 2 MINUTE),
  (5, 3, 5, NULL, 100.0, 'online', 'paid', 'DEMO-BKG-0005', UTC_TIMESTAMP() - INTERVAL 1440 MINUTE, UTC_TIMESTAMP() - INTERVAL 1440 MINUTE),
  (6, 3, 6, NULL, 100.0, 'online', 'refunded', 'DEMO-BKG-0006', UTC_TIMESTAMP() - INTERVAL 300 MINUTE, UTC_TIMESTAMP() - INTERVAL 300 MINUTE),
  (7, 4, 7, NULL, 100.0, 'online', 'paid', 'DEMO-BKG-0007', UTC_TIMESTAMP() - INTERVAL 1440 MINUTE, UTC_TIMESTAMP() - INTERVAL 1440 MINUTE),
  (8, 3, 8, NULL, 150.0, 'online', 'paid', 'DEMO-HIST-0008', TIMESTAMP(CURDATE() - INTERVAL 151 DAY, '10:00:00'), TIMESTAMP(CURDATE() - INTERVAL 151 DAY, '10:00:00')),
  (9, 3, 9, NULL, 90.0, 'online', 'paid', 'DEMO-HIST-0009', TIMESTAMP(CURDATE() - INTERVAL 96 DAY, '18:00:00'), TIMESTAMP(CURDATE() - INTERVAL 96 DAY, '18:00:00')),
  (10, 3, 10, NULL, 100.0, 'online', 'paid', 'DEMO-HIST-0010', TIMESTAMP(CURDATE() - INTERVAL 61 DAY, '09:00:00'), TIMESTAMP(CURDATE() - INTERVAL 61 DAY, '09:00:00')),
  (11, 3, NULL, 1, 75.0, 'cash', 'paid', 'DEMO-FINE-0011', TIMESTAMP(CURDATE() - INTERVAL 60 DAY, '09:00:00') + INTERVAL 120 MINUTE + INTERVAL 45 MINUTE + INTERVAL 10 MINUTE, TIMESTAMP(CURDATE() - INTERVAL 60 DAY, '09:00:00') + INTERVAL 120 MINUTE + INTERVAL 45 MINUTE),
  (12, 3, 11, NULL, 200.0, 'card', 'paid', 'DEMO-HIST-0012', TIMESTAMP(CURDATE() - INTERVAL 34 DAY, '15:00:00'), TIMESTAMP(CURDATE() - INTERVAL 34 DAY, '15:00:00')),
  (13, 3, 12, NULL, 100.0, 'online', 'refunded', 'DEMO-HIST-0013', TIMESTAMP(CURDATE() - INTERVAL 21 DAY, '11:00:00'), TIMESTAMP(CURDATE() - INTERVAL 21 DAY, '11:00:00')),
  (14, 3, 13, NULL, 100.0, 'online', 'paid', 'DEMO-HIST-0014', TIMESTAMP(CURDATE() - INTERVAL 20 DAY, '10:00:00'), TIMESTAMP(CURDATE() - INTERVAL 20 DAY, '10:00:00')),
  (15, 3, 14, NULL, 50.0, 'online', 'paid', 'DEMO-HIST-0015', TIMESTAMP(CURDATE() - INTERVAL 9 DAY, '13:00:00'), TIMESTAMP(CURDATE() - INTERVAL 9 DAY, '13:00:00')),
  (16, 3, 15, NULL, 40.0, 'cash', 'paid', 'DEMO-HIST-0016', TIMESTAMP(CURDATE() - INTERVAL 46 DAY, '08:00:00'), TIMESTAMP(CURDATE() - INTERVAL 46 DAY, '08:00:00')),
  (17, 3, 16, NULL, 60.0, 'online', 'paid', 'DEMO-HIST-0017', TIMESTAMP(CURDATE() - INTERVAL 13 DAY, '17:00:00'), TIMESTAMP(CURDATE() - INTERVAL 13 DAY, '17:00:00'));
SET FOREIGN_KEY_CHECKS = 1;
