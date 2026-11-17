-- Same value in the source dump and in CardActualizationService.
INSERT INTO public.settings(setting_name, num_value)
VALUES ('default_percent_by_tax', 8)
ON CONFLICT (setting_name) DO NOTHING;
