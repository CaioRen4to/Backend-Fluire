BEGIN;
ALTER TABLE public.usuarios
ADD COLUMN IF NOT EXISTS perfil VARCHAR(20);
UPDATE public.usuarios
SET perfil = 'admin'
WHERE perfil IS NULL;
ALTER TABLE public.usuarios
ALTER COLUMN perfil
SET DEFAULT 'professor';
ALTER TABLE public.usuarios
ALTER COLUMN perfil
SET NOT NULL;
DO $$ BEGIN IF NOT EXISTS (
    SELECT 1
    FROM pg_constraint
    WHERE conname = 'usuarios_perfil_check'
        AND conrelid = 'public.usuarios'::regclass
) THEN
ALTER TABLE public.usuarios
ADD CONSTRAINT usuarios_perfil_check CHECK (perfil IN ('admin', 'professor', 'dev'));
END IF;
END $$;
COMMIT;