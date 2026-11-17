-- Extracted from local vector_db dump (PostgreSQL 17, March 2025).
-- Six standalone tables; subject_data FK intentionally omitted.
-- Name: calculate_unit_economics(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.calculate_unit_economics() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    -- 1. discounted_price
    NEW.discounted_price := ROUND(
        CASE 
            WHEN NEW.price IS NOT NULL AND NEW.discount IS NOT NULL THEN NEW.price * (1 - COALESCE(NEW.discount, 0) / 100)
            ELSE NULL
        END, 2
    );

    -- 2. will_receive_wb
    NEW.will_receive_wb := ROUND(
        CASE 
            WHEN NEW.discounted_price IS NOT NULL AND NEW.commission_wb IS NOT NULL THEN NEW.discounted_price * COALESCE(NEW.commission_wb, 0) / 100
            ELSE NULL
        END, 2
    );

    -- 3. wb_expenses
    NEW.wb_expenses := ROUND(
        CASE 
            WHEN NEW.logistic_from_wb_wh_to_opp IS NOT NULL AND NEW.will_receive_wb IS NOT NULL THEN NEW.logistic_from_wb_wh_to_opp + COALESCE(NEW.will_receive_wb, 0)
            ELSE NULL
        END, 2
    );

    -- 4. simplified_tax_system
    NEW.simplified_tax_system := ROUND(
        CASE 
            WHEN NEW.discounted_price IS NOT NULL AND NEW.percent_by_tax IS NOT NULL THEN NEW.discounted_price * COALESCE(NEW.percent_by_tax, 0) / 100
            ELSE NULL
        END, 2
    );

    -- 5. will_be_credited_bank_account
    NEW.will_be_credited_bank_account := ROUND(
        CASE 
            WHEN NEW.discounted_price IS NOT NULL AND NEW.wb_expenses IS NOT NULL THEN NEW.discounted_price - COALESCE(NEW.wb_expenses, 0)
            ELSE NULL
        END, 2
    );

    -- 6. net_profit
    NEW.net_profit := ROUND(
        CASE 
            WHEN NEW.will_be_credited_bank_account IS NOT NULL AND NEW.simplified_tax_system IS NOT NULL AND NEW.cost_price IS NOT NULL THEN 
                NEW.will_be_credited_bank_account - COALESCE(NEW.simplified_tax_system, 0) - COALESCE(NEW.cost_price, 0)
            ELSE NULL
        END, 2
    );

    -- 7. profitability_percent
    NEW.profitability_percent := ROUND(
        CASE 
            WHEN NEW.net_profit IS NOT NULL AND NEW.cost_price IS NOT NULL AND NEW.cost_price != 0 THEN 
                (NEW.net_profit / NEW.cost_price) * 100
            ELSE NULL
        END, 2
    );

    -- 8. marginality_percent
    NEW.marginality_percent := ROUND(
        CASE 
            WHEN NEW.net_profit IS NOT NULL AND NEW.discounted_price IS NOT NULL AND NEW.discounted_price != 0 THEN 
                (NEW.net_profit / NEW.discounted_price) * 100
            ELSE NULL
        END, 2
    );
    -- 9. net_profit_by_personal_terms (новое поле)
    NEW.net_profit_by_personal_terms := ROUND(
        CASE 
            WHEN NEW.discounted_price IS NOT NULL AND NEW.cost_price IS NOT NULL THEN 
                NEW.discounted_price - (NEW.discounted_price * 0.25) - COALESCE(NEW.cost_price, 0)
            ELSE NULL
        END, 2
    );

    -- 10. marginality_percent_on_personal_terms (новое поле)
    NEW.marginality_percent_on_personal_terms := ROUND(
        CASE 
            WHEN NEW.net_profit_by_personal_terms IS NOT NULL 
                 AND NEW.discounted_price IS NOT NULL 
                 AND NEW.discounted_price != 0 THEN 
                (NEW.net_profit_by_personal_terms / NEW.discounted_price) * 100
            ELSE NULL
        END, 2
    );

    RETURN NEW;
END;
$$;


--

-- Name: set_default_percent_by_tax(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.set_default_percent_by_tax() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
  -- Если percent_by_tax не указано, берем значение из settings по имени настройки
  IF NEW.percent_by_tax IS NULL THEN
    SELECT num_value INTO NEW.percent_by_tax
    FROM settings
    WHERE setting_name = 'default_percent_by_tax';
  END IF;

  -- Если настройка не найдена, можно установить значение по умолчанию (например, 0)
  IF NEW.percent_by_tax IS NULL THEN
    NEW.percent_by_tax := 0.00;
  END IF;

  RETURN NEW;
END;
$$;


--

-- Name: update_last_check_datetime(); Type: FUNCTION; Schema: public; Owner: -
--

CREATE FUNCTION public.update_last_check_datetime() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
    IF NEW.purchase_price IS DISTINCT FROM OLD.purchase_price
       OR NEW.status_by_lvc IS DISTINCT FROM OLD.status_by_lvc THEN
        NEW.last_check_datetime = CURRENT_TIMESTAMP;
    END IF;
    RETURN NEW;
END;
$$;


--

-- Name: article; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.article (
    nm_id bigint NOT NULL,
    account text NOT NULL,
    vendor_code text NOT NULL,
    local_vendor_code text NOT NULL,
    created_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP
);


--

-- Name: card_data; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.card_data (
    id integer NOT NULL,
    article_id bigint NOT NULL,
    subject_name character varying(200),
    photo_link text,
    price integer,
    discount integer,
    length integer,
    width integer,
    height integer,
    barcode character varying(20),
    logistic_from_wb_wh_to_opp numeric(10,4),
    commission_wb numeric(5,2),
    last_update_time timestamp without time zone,
    rating numeric(3,2),
    manager character varying(255),
    local_card_name character varying(255),
    subject_id integer
);


--

-- Name: card_data_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.card_data_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--

-- Name: card_data_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.card_data_id_seq OWNED BY public.card_data.id;


--

-- Name: cost_price; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.cost_price (
    local_vendor_code text NOT NULL,
    date date NOT NULL,
    purchase_price integer,
    status_by_lvc text,
    created_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP,
    last_check_datetime timestamp without time zone,
    CONSTRAINT cost_price_check CHECK ((((status_by_lvc IS NOT NULL) AND (purchase_price IS NULL)) OR ((status_by_lvc IS NULL) AND (purchase_price IS NOT NULL))))
);


--

-- Name: current_stocks_quantity; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.current_stocks_quantity (
    id integer NOT NULL,
    article_id bigint NOT NULL,
    barcode character varying(20),
    quantity_type character varying(250),
    quantity integer,
    updated_data_time timestamp without time zone DEFAULT CURRENT_TIMESTAMP,
    created_at timestamp without time zone DEFAULT CURRENT_TIMESTAMP
);


--

-- Name: current_stocks_quantity_id_seq; Type: SEQUENCE; Schema: public; Owner: -
--

CREATE SEQUENCE public.current_stocks_quantity_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


--

-- Name: current_stocks_quantity_id_seq; Type: SEQUENCE OWNED BY; Schema: public; Owner: -
--

ALTER SEQUENCE public.current_stocks_quantity_id_seq OWNED BY public.current_stocks_quantity.id;


--

-- Name: settings; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.settings (
    setting_name character varying(255) NOT NULL,
    num_value numeric(12,2) NOT NULL
);


--

-- Name: unit_economics; Type: TABLE; Schema: public; Owner: -
--

CREATE TABLE public.unit_economics (
    article_id bigint NOT NULL,
    price numeric,
    discount numeric DEFAULT 0,
    cost_price numeric,
    percent_by_tax numeric,
    commission_wb numeric,
    logistic_from_wb_wh_to_opp numeric,
    last_update_time timestamp without time zone,
    discounted_price numeric,
    will_receive_wb numeric,
    wb_expenses numeric,
    simplified_tax_system numeric,
    will_be_credited_bank_account numeric,
    net_profit numeric,
    profitability_percent numeric,
    marginality_percent numeric,
    net_profit_by_personal_terms numeric,
    marginality_percent_on_personal_terms numeric,
    CONSTRAINT unit_economics_commission_wb_check CHECK (((commission_wb >= (0)::numeric) AND (commission_wb <= (100)::numeric))),
    CONSTRAINT unit_economics_cost_price_check CHECK ((cost_price >= (0)::numeric)),
    CONSTRAINT unit_economics_discount_check CHECK (((discount >= (0)::numeric) AND (discount <= (100)::numeric))),
    CONSTRAINT unit_economics_logistic_from_wb_wh_to_opp_check CHECK ((logistic_from_wb_wh_to_opp >= (0)::numeric)),
    CONSTRAINT unit_economics_percent_by_tax_check CHECK (((percent_by_tax >= (0)::numeric) AND (percent_by_tax <= (100)::numeric))),
    CONSTRAINT unit_economics_price_check CHECK ((price >= (0)::numeric))
);


--

-- Name: card_data id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.card_data ALTER COLUMN id SET DEFAULT nextval('public.card_data_id_seq'::regclass);


--

-- Name: current_stocks_quantity id; Type: DEFAULT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.current_stocks_quantity ALTER COLUMN id SET DEFAULT nextval('public.current_stocks_quantity_id_seq'::regclass);


--

-- Name: article article_account_vendor_code_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.article
    ADD CONSTRAINT article_account_vendor_code_key UNIQUE (account, vendor_code);


--

-- Name: article article_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.article
    ADD CONSTRAINT article_pkey PRIMARY KEY (nm_id);


--

-- Name: card_data card_data_article_id_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.card_data
    ADD CONSTRAINT card_data_article_id_key UNIQUE (article_id);


--

-- Name: card_data card_data_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.card_data
    ADD CONSTRAINT card_data_pkey PRIMARY KEY (id);


--

-- Name: cost_price cost_price_local_vendor_code_date_purchase_price_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.cost_price
    ADD CONSTRAINT cost_price_local_vendor_code_date_purchase_price_key UNIQUE (local_vendor_code, date, purchase_price);


--

-- Name: cost_price cost_price_local_vendor_code_date_status_by_lvc_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.cost_price
    ADD CONSTRAINT cost_price_local_vendor_code_date_status_by_lvc_key UNIQUE (local_vendor_code, date, status_by_lvc);


--

-- Name: current_stocks_quantity current_stocks_quantity_article_id_quantity_type_barcode_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.current_stocks_quantity
    ADD CONSTRAINT current_stocks_quantity_article_id_quantity_type_barcode_key UNIQUE (article_id, quantity_type, barcode);


--

-- Name: current_stocks_quantity current_stocks_quantity_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.current_stocks_quantity
    ADD CONSTRAINT current_stocks_quantity_pkey PRIMARY KEY (id);


--

-- Name: settings settings_pkey; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.settings
    ADD CONSTRAINT settings_pkey PRIMARY KEY (setting_name);


--

-- Name: unit_economics unit_economics_article_id_key; Type: CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.unit_economics
    ADD CONSTRAINT unit_economics_article_id_key UNIQUE (article_id);


--

-- Name: cost_price trig_update_last_check_datetime; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trig_update_last_check_datetime BEFORE UPDATE ON public.cost_price FOR EACH ROW EXECUTE FUNCTION public.update_last_check_datetime();


--

-- Name: unit_economics trigger_calculate_unit_economics; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trigger_calculate_unit_economics BEFORE INSERT OR UPDATE ON public.unit_economics FOR EACH ROW EXECUTE FUNCTION public.calculate_unit_economics();


--

-- Name: unit_economics trigger_set_default_percent_by_tax; Type: TRIGGER; Schema: public; Owner: -
--

CREATE TRIGGER trigger_00_set_default_percent_by_tax BEFORE INSERT ON public.unit_economics FOR EACH ROW EXECUTE FUNCTION public.set_default_percent_by_tax();


--

-- Name: card_data card_data_article_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.card_data
    ADD CONSTRAINT card_data_article_id_fkey FOREIGN KEY (article_id) REFERENCES public.article(nm_id) ON DELETE CASCADE;


--

-- Name: current_stocks_quantity current_stocks_quantity_article_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.current_stocks_quantity
    ADD CONSTRAINT current_stocks_quantity_article_id_fkey FOREIGN KEY (article_id) REFERENCES public.article(nm_id) ON DELETE CASCADE;


--

-- Name: unit_economics unit_economics_article_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: -
--

ALTER TABLE ONLY public.unit_economics
    ADD CONSTRAINT unit_economics_article_id_fkey FOREIGN KEY (article_id) REFERENCES public.article(nm_id) ON DELETE CASCADE;


--
-- PostgreSQL database dump complete
--


-- Fields required by the current job, absent from the old snapshot.
ALTER TABLE public.card_data ADD COLUMN chrt_id bigint, ADD COLUMN weight_brutto numeric;
ALTER TABLE public.article ADD COLUMN sizes jsonb;
