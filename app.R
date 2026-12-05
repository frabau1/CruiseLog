#library(tidyverse)
library(tidyr)
library(stringr)
library(dplyr)
library(readr)
#library(xlsx)
#library(sqldf)
library(sf)
library(tmap)
tmap_mode("view")
#library(DT)
library(shiny)
library(shinythemes)
library(data.table)
#library(ggplot2)
library(RColorBrewer)



# setwd(dirname(rstudioapi::getActiveDocumentContext()$path))
# getwd()

# theme <- bslib::bs_theme(
#   bg = "white",
#   fg = "black",
#   base_font = "Source Sans Pro"
# )
#
# bslib::bs_theme_preview(theme)

# Initialize missing data before loading local logs and reference tables.
source("initialize_data.R")
data_dir <- Sys.getenv("CRUISE_LOG_DATA_DIR", unset = ".")
initialize_data(data_dir)

S00_Log <- nanoparquet::read_parquet(file.path(data_dir, "S00_Log.parquet"))
S00_Port_Shapefile <- read_port_catalog(data_dir)
S00_Stub_Ship <- nanoparquet::read_parquet(file.path(data_dir, "S00_Stub_Ship.parquet"))
S00_Ship_Meta_Data <- nanoparquet::read_parquet(file.path(data_dir, "S00_Ship_Meta_Data.parquet"))

S00_Ship_Meta_Data <- S00_Ship_Meta_Data %>%
  filter(!is.null(Value))

#Join Log on Port Shapefile ----
#++++++++++++++++++++++++++++++++++++++++++++++++++++
S00_Log <- S00_Log %>%
  left_join(S00_Port_Shapefile, by='Port') %>%
  st_as_sf()

S00_Log <- S00_Log %>%
  st_drop_geometry(.)

#Derive Selection Options Based on Log File  ----
#++++++++++++++++++++++++++++++++++++++++++++++++++++
# Shiny displays the names and sends the original cruise numbers to the filters.
cruise_number_choices <- function(log) {
  numbers <- sort(unique(log$Cruise_Number))
  ships <- trimws(log$Ship)
  has_ship <- !is.na(ships) & nzchar(ships)
  ship_names <- ships[has_ship][match(numbers, log$Cruise_Number[has_ship])]
  values <- as.character(numbers)
  labels <- ifelse(is.na(ship_names), values, paste(values, ship_names, sep = " - "))
  c(ALL = "ALL", setNames(values, labels))
}

# Use a finite year range before the first cruise has been recorded.
log_years <- as.integer(S00_Log$Year)
log_years <- log_years[!is.na(log_years)]
if (!length(log_years)) log_years <- as.integer(format(Sys.Date(), "%Y"))
MinYear <- min(log_years)
MaxYear <- max(max(log_years), MinYear + 1L)

PortList <- sort(unique(S00_Log$Port))
PortList <- PortList[PortList != "At Sea"]

LineList <- sort(unique(S00_Log$Line))

CountryList <- sort(unique(S00_Log$Country))
CountryList <- CountryList[CountryList != "At Sea"]

PeopleList <- sort(unique(trimws(gsub('&', '', unlist(strsplit(unlist(S00_Log$With), ','))))))

LinesAndShips <- S00_Ship_Meta_Data %>%
  filter(Item == 'Operator') %>%
  filter(!Value %like% '19') %>%
  filter(!Value %like% '20') %>%
  filter(!Value == 'out of service') %>%
  distinct(ship, Value) %>%
  select(ship, line = Value)

#Clean Up Ship List Datasets----
#++++++++++++++++++++++++++++++++++++++++++++++++++++
#names(S00_Stub_Ship)[2] <- 'Ship'


# Define UI ----
#++++++++++++++++++++++++++++++++++++++++++++++++++++
ui <- fluidPage(
  title = "Cruise Log",

  #icon(name="fa-solid fa-ship", lib = 'font-awesome')
  # Set Theme ----
  #++++++++++++++++++++++++++++++++++++++++++++++++++++
  theme = shinytheme("spacelab"),
  #see https://bootswatch.com/ for list of themes
  #theme = bslib::bs_theme(bootswatch = "spacelab"),

  # Set Title Panel Name ----
  #++++++++++++++++++++++++++++++++++++++++++++++++++++
  titlePanel("Cruise Log"),

  # SideBar ----
  #++++++++++++++++++++++++++++++++++++++++++++++++++++
  sidebarLayout(
    sidebarPanel(
      sliderInput("YearSlider", h4("Year Range"),
                  min = MinYear, max = MaxYear, value = c(MinYear, MaxYear), sep = ''),
      selectInput("CruiseNum", h4("Cruise Number:"),
                  choices = cruise_number_choices(S00_Log)),
      selectInput("Line", h4("Cruise Line:"),
                  choices = c('ALL', LineList)),
      selectInput("Ship", h4("Ship:"),
                  choices = c('ALL', sort(unique(S00_Log$Ship)))),
      selectInput("People", h4("Cruising With:"),
                  choices = c('ALL',PeopleList)),
      selectInput("Country", h4("Country:"),
                  choices = c('ALL', CountryList)),
      selectInput("Port", h4("Port:"),
                  choices = c('ALL', PortList)),
    ),
    # Main Panel ----
    #++++++++++++++++++++++++++++++++++++++++++++++++++++
    mainPanel(
      tabsetPanel(type = "tabs",

                  # Tab - Map ----
                  #++++++++++++++++++++++++++++++++++++++++++++++++++++
                  tabPanel('Map',
                           tags$style(type = "text/css",
                                      "#map {height: calc(100vh - 80px) !important;}"),
                           tmapOutput('map')),

                  # Tab - Histogram ----
                  #++++++++++++++++++++++++++++++++++++++++++++++++++++
                  #tabPanel('Histogram',plotOutput('Histogram')),

                  # Tab - Summary ----
                  #++++++++++++++++++++++++++++++++++++++++++++++++++++
                  tabPanel('Summary',
                           fluidRow(tableOutput('Summary1')),
                           fluidRow(tableOutput('Summary2')),
                           fluidRow(tableOutput('Summary3'))
                  ),
                  # Tab - Detail Log ----
                  #++++++++++++++++++++++++++++++++++++++++++++++++++++
                  tabPanel('Detail Log', dataTableOutput('Detail_Log')),
                  # Tab - Person ----
                  #++++++++++++++++++++++++++++++++++++++++++++++++++++
                  tabPanel('by Person',dataTableOutput('SummarybyPerson')),

                  # Tab - Line ----
                  #++++++++++++++++++++++++++++++++++++++++++++++++++++
                  tabPanel('by Line',dataTableOutput('SummaryByLine')),

                  # Tab - Year ----
                  #++++++++++++++++++++++++++++++++++++++++++++++++++++
                  tabPanel('by Year',dataTableOutput('SummaryByYear')),

                  # Tab - Ship ----
                  #++++++++++++++++++++++++++++++++++++++++++++++++++++
                  tabPanel('by Ship',dataTableOutput('SummaryByShip')),

                  # Tab - Country ----
                  #++++++++++++++++++++++++++++++++++++++++++++++++++++
                  tabPanel('by Country', dataTableOutput('SummarybyCountry')),

                  # Tab - Port ----
                  #++++++++++++++++++++++++++++++++++++++++++++++++++++
                  tabPanel('by Port', dataTableOutput('SummarybyPort')),

                  # Tab - Cruise  ----
                  #++++++++++++++++++++++++++++++++++++++++++++++++++++
                  tabPanel('by Cruise', dataTableOutput('SummarybyCruise')),

                  # # Tab - Ships We've Sailed MetaData  ----
                  #++++++++++++++++++++++++++++++++++++++++++++++++++++
                  #tabPanel("Ships We've Sailed MetaData", dataTableOutput('Ship_Data')),

                  # Tab - All Ship MetaData  ----
                  #++++++++++++++++++++++++++++++++++++++++++++++++++++
                  tabPanel('All Ship MetaData',
                           checkboxInput("WeHaveSailedOn", "Show only ships in the cruise log", value = FALSE, width = NULL),
                           selectInput("All_Lines", h4("All Lines:"),
                                       choices = c('ALL', sort(unique(LinesAndShips$line)))),
                           selectInput("All_Ships", h4("All Ships:"),
                                       choices = c('ALL', sort(unique(LinesAndShips$ship)))),
                           selectInput("Item", h4("Item"),
                                       choices=c('ALL', sort(unique(S00_Ship_Meta_Data$Item)))),
                           dataTableOutput('All_Ship_Data'))

                  # Tab - DevText  ----
                  #++++++++++++++++++++++++++++++++++++++++++++++++++++
                  # , tabPanel('devtext', dataTableOutput('DevTable'))
                  #            #uiOutput('devText'))
      )
    )


  )
)


# Define server logic ----
#++++++++++++++++++++++++++++++++++++++++++++++++++++
server <- function(input, output, session) {

  # Initialize Reactive Values ----
  #++++++++++++++++++++++++++++++++++++++++++++++++++++
  selected_vals = reactiveValues(StartYear = MinYear,
                                 EndYear = MaxYear,
                                 CruiseNum = 'ALL',
                                 Line = 'ALL',
                                 Port = 'ALL',
                                 Country = 'ALL',
                                 Ship = 'ALL',
                                 People = 'ALL',
                                 Data = S00_Log,
                                 All_Lines = 'ALL',
                                 All_Ships = 'ALL',
                                 Item = 'ALL',
                                 WeHaveSailedOn = FALSE
  )

  # Observe and update reactive values based on menu selections ----
  #++++++++++++++++++++++++++++++++++++++++++++++++++++
  # startyear <- reactive({input$YearSlider[1]})
  # endyear <- reactive({input$YearSlider[2]})

  observe({
    req(input$YearSlider,
        input$CruiseNum,
        input$Line,
        input$Ship,
        input$Port,
        input$People,
        input$Country,
        input$Item) #,
    #input$WeHaveSailedOn)

    selected_vals$StartYear <- input$YearSlider[1]
    selected_vals$EndYear <- input$YearSlider[2]
    selected_vals$CruiseNum <- input$CruiseNum
    selected_vals$Line <- input$Line
    selected_vals$Port <- input$Port
    selected_vals$Ship <- input$Ship
    selected_vals$People <- input$People
    selected_vals$Country <- input$Country

    selected_vals$All_Lines <- input$All_Lines
    selected_vals$All_Ships <- input$All_Ships
    selected_vals$Item <- input$Item
    selected_vals$WeHaveSailedOn <- input$WeHaveSailedOn

  })

  # Data Object - selData ----
  #++++++++++++++++++++++++++++++++++++++++++++++++++++
  selData <- reactive({
    tmp <- S00_Log %>%
      filter(
        Year >= selected_vals$StartYear &
          Year <= selected_vals$EndYear
      )

    if(selected_vals$CruiseNum != 'ALL') {tmp <- tmp %>% filter(Cruise_Number == selected_vals$CruiseNum)}

    if(selected_vals$People != 'ALL') {tmp <- tmp %>% filter(str_detect(With,selected_vals$People))}

    if(selected_vals$Country != 'ALL') {tmp <- tmp %>% filter(Country == selected_vals$Country)}

    if(selected_vals$Port != 'ALL') {tmp <- tmp %>% filter(Port == selected_vals$Port)}

    if(selected_vals$Line != 'ALL') {tmp <- tmp %>% filter(Line == selected_vals$Line)}

    if(selected_vals$Ship != 'ALL') {tmp <- tmp %>% filter(Ship == selected_vals$Ship)}

    tmp %>%
      arrange(Date)
    # select(-Year)
  })

  # Data Object - SummarySelDataByPort ----
  # (Used in Map, Summary, and Port Tabs)
  #++++++++++++++++++++++++++++++++++++++++++++++++++++
  SummarySelDataByPort <- reactive({
    selData() %>%
      filter(is.na(Port) == FALSE) %>%
      mutate(With2 = str_split(With, ',')) %>%
      unnest_longer(c(With2)) %>%
      mutate(With2 = trimws(With2)) %>%
      group_by(Port) %>%
      summarize(Num_Visits = n_distinct(Cruise_Number),
                Days_In_Port = n_distinct(Date),
                With = toString(paste('[',unique(With2), ']\n',sep='')),
                Ships = toString(paste('[',unique(Ship), ']\n',sep='')),
                First_Visit = first(Date),
                Last_Visit = last(Date)
      )
  })


  # Data Object - Ship_Data ----
  #++++++++++++++++++++++++++++++++++++++++++++++++++++
  Ship_Data <- reactive({
    tmp <- S00_Stub_Ship %>%
      filter(ship %in% S00_Log$Ship)

    if(selected_vals$Line != 'ALL') {tmp <- tmp %>% filter(Operator == selected_vals$Line)}

    if(selected_vals$Ship != 'ALL') {tmp <- tmp %>% filter(ship == selected_vals$Ship)}

    tmp %>%
      arrange(Operator,ship)
  })


  # Data Object - All Ship Metadata ----
  #++++++++++++++++++++++++++++++++++++++++++++++++++++
  All_Ship_Data <- reactive({

    tmp <- S00_Ship_Meta_Data %>%
      inner_join(LinesAndShips, by = 'ship') %>%
      filter(!is.null(Value))

    if(selected_vals$WeHaveSailedOn != FALSE)
      #{print("test true false")}
    {tmp <- tmp %>% filter(ship %in% S00_Log$Ship)}

    if(selected_vals$All_Lines != 'ALL') {tmp <- tmp %>% filter(line == selected_vals$All_Lines)}

    if(selected_vals$All_Ships != 'ALL') {tmp <- tmp %>% filter(ship == selected_vals$All_Ships)}

    if(selected_vals$Item != 'ALL') {tmp <- tmp %>% filter(Item == selected_vals$Item)}

    tmp <- tmp %>%
      select(line, ship, Item, Value) %>%
      #filter(!Item %in% c('Name', 'Operator')) %>%
      arrange(ship,line, Item)
  })

  # Update - Cruise Number selection based on other criteria ----
  #++++++++++++++++++++++++++++++++++++++++++++++++++++
  observe({

    updateSelectInput(session = session,
                      inputId = "CruiseNum",
                      choices = cruise_number_choices(selData()),
                      selected = selected_vals$CruiseNum)
  })


  # Update - Ship selection based on other criteria ----
  #++++++++++++++++++++++++++++++++++++++++++++++++++++
  observe({

    tmp <- as.data.frame(selData())

    tmp <- sort(unique(tmp$Ship))

    tmp <- c('ALL', tmp)

    updateSelectInput(session = session,
                      inputId = "Ship",
                      choices = tmp,
                      selected = selected_vals$Ship)
  })

  # Update - Line selection based on other criteria ----
  #++++++++++++++++++++++++++++++++++++++++++++++++++++
  observe({

    tmp <- as.data.frame(selData())

    tmp <- sort(unique(tmp$Line))

    tmp <- c('ALL', tmp)

    updateSelectInput(session = session,
                      inputId = "Line",
                      choices = tmp,
                      selected = selected_vals$Line)
  })

  # Update - People selection based on other criteria ----
  #++++++++++++++++++++++++++++++++++++++++++++++++++++
  observe({

    tmp <- as.data.frame(selData())

    tmp <-
      tmp %>%
      mutate(With2 = str_split(With, ',')) %>%
      unnest_longer(c(With2)) %>%
      mutate(People = trimws(With2)) %>%
      select(People) %>%
      filter(!is.na(People)) %>%
      distinct() %>%
      arrange(People)

    tmp <- sort(unique(tmp$People))

    tmp <- c('ALL', tmp)

    updateSelectInput(session = session,
                      inputId = "People",
                      choices = tmp,
                      selected = selected_vals$People)
  })


  # Update - Port selection based on other criteria ----
  #++++++++++++++++++++++++++++++++++++++++++++++++++++
  observe({

    tmp <- as.data.frame(selData())

    tmp <- sort(unique(tmp$Port))

    tmp <- tmp[tmp != "At Sea"]

    tmp <- c('ALL', tmp)

    updateSelectInput(session = session,
                      inputId = "Port",
                      choices = tmp,
                      selected = selected_vals$Port)
  })

  # Update - Country selection based on other criteria ----
  #++++++++++++++++++++++++++++++++++++++++++++++++++++
  observe({

    tmp <- as.data.frame(selData())

    tmp <- sort(unique(tmp$Country))

    tmp <- tmp[tmp != "At Sea"]

    tmp <- c('ALL', tmp)

    updateSelectInput(session = session,
                      inputId = "Country",
                      choices = tmp,
                      selected = selected_vals$Country)
  })


  # Update - ASM All_Lines Selection Based on Other Criteria ----
  #++++++++++++++++++++++++++++++++++++++++++++++++++++
  observe({

    tmp <- as.data.frame(All_Ship_Data())

    tmp <- sort(unique(tmp$line))

    tmp <- c('ALL', tmp)

    updateSelectInput(session = session,
                      inputId = "All_Lines",
                      choices = tmp,
                      selected = selected_vals$All_Lines)
  })

  # Update - ASM All_Ships Selection Based on Other Criteria ----
  #++++++++++++++++++++++++++++++++++++++++++++++++++++
  observe({

    tmp <- as.data.frame(All_Ship_Data())

    tmp <- sort(unique(tmp$ship))

    tmp <- c('ALL', tmp)

    updateSelectInput(session = session,
                      inputId = "All_Ships",
                      choices = tmp,
                      selected = selected_vals$All_Ships)
  })

  # Update - ASM Item Selection Based on Other Criteria ----
  #++++++++++++++++++++++++++++++++++++++++++++++++++++
  observe({

    tmp <- as.data.frame(All_Ship_Data())

    tmp <- sort(unique(tmp$Item))

    tmp <- c('ALL', tmp)

    updateSelectInput(session = session,
                      inputId = "Item",
                      choices = tmp,
                      selected = selected_vals$Item)
  })

  # Output - Dev Text ----
  #++++++++++++++++++++++++++++++++++++++++++++++++++++
  output$devText <- renderTable({
    MariaDBTest
  })
  # <- renderUI({
  #   HTML(startyear(), ' ', endyear())
  # })


  # Output - Detail Log ----
  #++++++++++++++++++++++++++++++++++++++++++++++++++++
  output$Detail_Log <- renderDataTable({
    Table <- selData() %>%
      select(-Year, -PortName, -Country, -url)

    Table
  })



  # Output - Map ----
  #++++++++++++++++++++++++++++++++++++++++++++++++++++
  output$map <- renderTmap({

    #m1 - ports
    m1 <-merge(SummarySelDataByPort(), S00_Port_Shapefile, by = c('Port'))

    m1 <- st_as_sf(m1)
    # A route can only be drawn when the log contains geocoded port visits.
    validate(need(nrow(m1) > 0, "No mapped port visits for this selection."))

    #m2 - Trip Lines - only run this if trip is selected
    if (selected_vals$CruiseNum != 'ALL') {

      m2 <- merge(S00_Log, S00_Port_Shapefile, by=c('Port')) %>%
        st_as_sf(.)

      m2 <- m2 %>%
        filter(Cruise_Number == selected_vals$CruiseNum) %>%
        select(Cruise_Number, PortName.x, Date) %>%
        group_by(Cruise_Number) %>%
        arrange(Cruise_Number, Date) %>%
        dplyr::summarise(do_union = FALSE) %>%
        st_cast("LINESTRING")

      #Trip Ports

      m3 <- merge(S00_Log, S00_Port_Shapefile, by = c('Port')) %>%
        filter(Cruise_Number == selected_vals$CruiseNum)

      m3 <- m3 %>%
        group_by(Cruise_Number) %>%
        arrange(Date) %>%
        mutate(CruiseDay = difftime(Date, first(Date), units = c('days'))) %>%
        mutate(Day = as.numeric(CruiseDay)) %>%
        st_as_sf(.)
    }

    # Normal Map without Trip Lines - dots shaded by number of days in port
    if (selected_vals$CruiseNum == 'ALL'){
      Map <- tm_shape(m1) +
        tm_dots(col = "Days_In_Port",
                size = "Days_In_Port",
                alpha = .4,
                popup.vars = c("Itinerary Visits" = "Num_Visits",
                               "Days In Port" = "Days_In_Port",
                               "First Visit" = "First_Visit",
                               "Last Visit" = "Last_Visit",
                               "With" = "With",
                               "Ships" = "Ships")) #+
        #popup.format = list(html.escape = F) +
        #tm_basemap(server = providers$Esri.WorldGrayCanvas) +
        #tm_basemap(server = providers$OpenStreetMap) +
        #tm_basemap(server = providers$OpenTopoMap) +
        #tm_basemap(server = providers$Esri.WorldTopoMap) +
        #tm_basemap(server = providers$Esri.WorldImagery)
    }

    #Add Trip Lines
    if (selected_vals$CruiseNum != 'ALL')
    {Map <- tm_shape(m3) +
      tm_dots(col = "Day",
              palette = 'Reds',
              size = "Day",
              style='cont',
              alpha = .4,
              popup.vars = c("Date")) +
      #popup.format = list(html.escape = F) +
      #tm_basemap(server = providers$Esri.WorldGrayCanvas) +
      #tm_basemap(server = providers$OpenStreetMap) +
      #tm_basemap(server = providers$OpenTopoMap) +
      #tm_basemap(server = providers$Esri.WorldTopoMap) +
      #tm_basemap(server = providers$Esri.WorldImagery)  +
      tm_shape(m2) +
      tm_lines(scale = 3, col='red')
    }

    pdf(file = NULL)


    Map
  })

  # Output - Histogram ----
  #++++++++++++++++++++++++++++++++++++++++++++++++++++
  # output$Histogram <- renderPlot({
  #   tmp<- selData() %>%
  #     mutate(Year = as.numeric(Year))
  #
  #   # ggplot(selData(), aes(x=Year)) +
  #   #   geom_histogram(binwidth=1, stat="count", colour="black", fill="white") +
  #   #   labs(title="Days/Year",x="Year", y = "Count")+
  #   #   geom_density(col="black")  +
  #   #   theme_classic()
  #
  #   YearTicks <- seq(StartYear, EndYear, by=1)
  #
  #   p <- ggplot(data=tmp, aes(x=factor(Year))) +
  #     geom_bar(stat="count", fill='blue') +
  #     scale_x_continuous(name='Year', limits=StartYear:EndYear, labels=StartYear:EndYear)
  #     # scale_x_discrete(limits=seq(StartYear, EndYear, by=1))+
  #     # scale_x_discrete(breaks=seq(StartYear, EndYear, by=1))+
  #     # scale_x_discrete(labels=seq(StartYear, EndYear, by=1))
  #
  #   print(p)
  # })

  # Output - Histogram ----
  #++++++++++++++++++++++++++++++++++++++++++++++++++++
  # output$Histogram <- renderPlot({
  #
  #   tmp <- as.data.frame(selData())
  #
  #   ggplot(tmp, aes(x=Year)) +
  #     geom_histogram(binwidth=1, colour="black", fill="white") +
  #     labs(title="Days/Year",x="Year", y = "Count")+
  #     geom_density(col="black")  +
  #     theme_classic()
  #
  # })

  # Output - Summary 1 - Totals ----
  #++++++++++++++++++++++++++++++++++++++++++++++++++++
  output$Summary1 <- renderTable({

    tmp <- S00_Log #as.data.frame(selData())

    tmp1 <- tmp %>%
      mutate(
        PortCounter = case_when(
          Port != 'At Sea' ~ 1,
          TRUE ~ 0
        )
      ) %>%
      group_by(Date) %>%
      mutate(PortCount = sum(PortCounter),
             Ports = toString(paste('[',unique(Port[!Port == 'At Sea']), ']\n',sep=''))
      )

    tmp2 <- tmp1 %>%
      ungroup() %>%
      summarize(
        Total_Nights = n_distinct(Date) - n_distinct(Cruise_Number),
        Total_Days_Crusing = n_distinct(Date),
        Sailings = n_distinct(Cruise_Number),
        Cruise_Lines = n_distinct(Line),
        Ships = n_distinct(Ship),
        Ports_Visited = n_distinct(Port[PortCounter > 0]),
        Countries_Visited = n_distinct(Country[PortCounter > 0]),
        First = first(Date),
        Last = last(Date),

        # Sea_Days = n_distinct(Date[PortCounter == 0]),
        # Port_Days_Excluding_Embarkation_And_Disembarkation = n_distinct(Date[PortCounter > 0 & Date != min(Date) & Date != max(Date)]),
        # Days_With_Multiple_Ports = n_distinct(Date[PortCount > 1]),
        # Years = n_distinct(Year),

      ) %>%
      mutate(First = format(First,"%Y-%m-%d"),
             Last = format(Last,"%Y-%m-%d")
      )

    tmp4 <- gather(tmp2)

    names(tmp4)[1]<-'Statistic'
    tmp4$Statistic <- gsub('_',' ', tmp4$Statistic)
    tmp4$Statistic <- gsub(' Per ','/', tmp4$Statistic)

    tmp4

  })

  # Output - Summary 2 - Min-Max_Avg ----
  #++++++++++++++++++++++++++++++++++++++++++++++++++++
  output$Summary2 <- renderTable({

    tmp <- as.data.frame(selData())
    validate(need(nrow(tmp) > 0, "No cruises for this selection."))

    tmp2 <- tmp %>%
      #filter(!Port == 'At Sea') %>%
      group_by(Cruise_Number) %>%
      summarise(Start = min(Date),
                End = max(Date),
                Ships = n_distinct(Ship),
                Num_Countries = n_distinct(Country[Port != 'At Sea']),
                Num_Ports = n_distinct(Port[Port != 'At Sea']),
                Num_Sea_Days = length(Port[Port == 'At Sea'])) %>%
      mutate(Cruise_Length_Days = End-Start +1,
             Cruise_Length_Nights = End-Start) %>%
      summarize(
        Max.Nights_Per_Cruise = max(Cruise_Length_Nights),
        Min.Nights_Per_Cruise = min(Cruise_Length_Nights),
        Avg.Nights_Per_Cruise = round(mean(Cruise_Length_Nights), digits = 2),

        Max.Days_Per_Cruise = max(Cruise_Length_Days),
        Min.Days_Per_Cruise = min(Cruise_Length_Days),
        Avg.Days_Per_Cruise = round(mean(Cruise_Length_Days), digits = 2),

        Max.Countries_Per_Cruise = max(Num_Countries),
        Min.Countries_Per_Cruise = min(Num_Countries),
        Avg.Countries_Per_Cruise = round(mean(Num_Countries), digits = 2),

        Max.Ports_Per_Cruise = max(Num_Ports),
        Min.Ports_Per_Cruise = min(Num_Ports),
        Avg.Ports_Per_Cruise = round(mean(Num_Ports), digits = 2),

        Max.Sea_Days_Per_Cruise = max(Num_Sea_Days),
        Min.Sea_Days_Per_Cruise = min(Num_Sea_Days),
        Avg.Sea_Days_Per_Cruise = round(mean(Num_Sea_Days), digits = 2)
      )


    tmp3 <- gather(tmp2)
    names(tmp3)[1]<- 'type'

    tmp4 <- tmp3 %>%
      separate(type, into =c('Stat', 'Item'), sep='\\.')

    #separate_wider_delim(col=type, names = c('Stat', 'Item'), delim =  '.')

    tmp5 <- tmp4 %>%
      pivot_wider(names_from = Stat, values_from = value )

    tmp5$Item <- gsub('_',' ', tmp5$Item)
    tmp5$Item <- gsub(' Per ','/', tmp5$Item)

    tmp5$Max <- as.integer(tmp5$Max) #format(tmp4$Max, digits=NULL)
    tmp5$Min <- as.integer(tmp5$Min) #format(tmp4Min, digits=NULL)

    # tmp5 <- tmp4 %>%
    # mutate(Max = round(Max), Min = round(Min)) %>%
    # select(Item, Max,Min,Avg)

    tmp5

  })

  # Output - Summary 3 - Ship Statistics ----
  #++++++++++++++++++++++++++++++++++++++++++++++++++++
  output$Summary3 <- renderTable({

    tmp <- as.data.frame(selData())

    #tmp <- S00_Log

    tmp2 <- S00_Stub_Ship %>%
      filter(ship %in% tmp$Ship)
    validate(need(nrow(tmp2) > 0, "No ship statistics for this selection."))

    tmp_s1p1 <- tmp2 %>%
      slice(which.max(Tonnage)) %>%
      mutate(Statistic = 'Biggest Ship (in Tons)') %>%
      select(Statistic, ship, Value = Tonnage)

    tmp_s1p1$Value <- format(tmp_s1p1$Value, big.mark=",", scientific = FALSE)

    tmp_s1p2 <- tmp2 %>%
      slice(which.min(Tonnage)) %>%
      mutate(Statistic = 'Smallest Ship (in Tons)') %>%
      select(Statistic, ship, Value = Tonnage)

    tmp_s1p2$Value <- format(tmp_s1p2$Value, big.mark=",", scientific = FALSE)

    tmp_s2p1 <- tmp2 %>%
      slice(which.max(Length_Feet)) %>%
      mutate(Statistic = 'Longest Ship (in ft)') %>%
      select(Statistic, ship, Value = Length_Feet)

    tmp_s2p1$Value <- format(tmp_s2p1$Value, digits = 1, big.mark=",", scientific = FALSE)


    tmp_s2p2 <- tmp2 %>%
      slice(which.min(Length_Feet)) %>%
      mutate(Statistic = 'Shortest Ship (in ft)') %>%
      select(Statistic, ship, Value = Length_Feet)

    tmp_s2p2$Value <- format(tmp_s2p2$Value, digits = 1, big.mark=",", scientific = FALSE)


    tmp_s3p1 <- tmp2 %>%
      slice(which.max(Capacity)) %>%
      mutate(Statistic = 'Largest Capacity (Passengers)') %>%
      select(Statistic, ship, Value = Capacity)

    tmp_s3p1$Value <- format(tmp_s3p1$Value, big.mark=",", scientific = FALSE)


    tmp_s3p2 <- tmp2 %>%
      slice(which.min(Capacity)) %>%
      mutate(Statistic = 'Smallest Capacity (Passengers)') %>%
      select(Statistic, ship, Value = Capacity)

    tmp_s3p2$Value <- format(tmp_s3p2$Value, big.mark=",", scientific = FALSE)

    tmp_s4p1 <- tmp2 %>%
      slice(which.max(Began_Operation)) %>%
      mutate(Statistic = 'Newest Ship') %>%
      select(Statistic, ship, Value = Began_Operation)

    tmp_s4p2 <- tmp2 %>%
      slice(which.min(Began_Operation)) %>%
      mutate(Statistic = 'Oldest Ship') %>%
      select(Statistic, ship, Value = Began_Operation)

    tmp3 <- rbind(
      tmp_s1p1,
      tmp_s1p2,

      tmp_s2p1,
      tmp_s2p2,

      tmp_s3p1,
      tmp_s3p2,

      tmp_s4p2,
      tmp_s4p1)

    tmp3

  })

  # Output - Summary By Person----
  #++++++++++++++++++++++++++++++++++++++++++++++++++++
  output$SummarybyPerson <- renderDataTable({

    tmp <- as.data.frame(selData())

    table <- tmp %>%
      mutate(With2 = str_split(With, ',')) %>%
      unnest_longer(c(With2)) %>%
      mutate(People = trimws(With2)) %>%
      group_by(People) %>%
      filter(is.na(People) == FALSE) %>%
      summarize(
        Num_Cruises = n_distinct(Cruise_Number),
        Days_Aboard = n_distinct(Date),
        Nights_Aboard = n_distinct(Date) - n_distinct(Cruise_Number),
        Num_Ships = n_distinct(Ship),
        Ships = toString(paste('[',unique(Ship), ']\n',sep='')),
        Num_Countries = n_distinct(Country, na.rm=TRUE),
        Countries = toString(paste('[',unique(na.omit(Country)), ']\n',sep='')),
        First_Day = first(Date),
        Last_Day = last(Date),
      )
  })

  # Output - Summary By Year----
  #++++++++++++++++++++++++++++++++++++++++++++++++++++
  output$SummaryByYear <- renderDataTable({
    table <- selData() %>%
      mutate(With2 = str_split(With, ',')) %>%
      unnest_longer(c(With2)) %>%
      mutate(With2 = trimws(With2)) %>%
      group_by(Year) %>%
      summarize(Days_Aboard = n_distinct(Date),
                Nights_Aboard = n_distinct(Date) - n_distinct(Cruise_Number),
                Sailings = n_distinct(Cruise_Number),
                With = toString(paste('[',unique(With2), ']\n',sep='')),
                Ships = toString(paste('[',unique(Ship), ']\n',sep='')),
                Num_Countries = n_distinct(Country, na.rm=TRUE),
                Countries = toString(paste('[',unique(na.omit(Country)), ']\n',sep='')),
                First_Onboard = first(Date),
                Last_Onboard = last(Date))
  })

  # Output - Summary By Line----
  #++++++++++++++++++++++++++++++++++++++++++++++++++++
  output$SummaryByLine <- renderDataTable({
    table <- selData() %>%
      mutate(With2 = str_split(With, ',')) %>%
      unnest_longer(c(With2)) %>%
      mutate(With2 = trimws(With2)) %>%
      group_by(Line) %>%
      summarize(Days_Aboard = n_distinct(Date),
                Nights_Aboard = n_distinct(Date) - n_distinct(Cruise_Number),
                Sailings = n_distinct(Cruise_Number),
                With = toString(paste('[',unique(With2), ']\n',sep='')),
                Ships = toString(paste('[',unique(Ship), ']\n',sep='')),
                Num_Countries = n_distinct(Country, na.rm=TRUE),
                Countries = toString(paste('[',unique(na.omit(Country)), ']\n',sep='')),
                First_Onboard = first(Date),
                Last_Onboard = last(Date))
  })



  # Output - Summary By Ship----
  #++++++++++++++++++++++++++++++++++++++++++++++++++++
  output$SummaryByShip <- renderDataTable({
    table <- selData() %>%
      mutate(With2 = str_split(With, ',')) %>%
      unnest_longer(c(With2)) %>%
      mutate(With2 = trimws(With2)) %>%
      group_by(Ship) %>%
      summarize(Days_Aboard = n_distinct(Date),
                Nights_Aboard = n_distinct(Date) - n_distinct(Cruise_Number),
                Sailings = n_distinct(Cruise_Number),
                With = toString(paste('[',unique(With2), ']\n',sep='')),
                First_Onboard = first(Date),
                Last_Onboard = last(Date))

    table2 <- table %>%
      left_join(Ship_Data(), by=c('Ship'='ship')) %>%
      mutate(TonPerPass = Tonnage/Capacity,
             LengthPerPass = Length_Feet/Capacity)

    table2
  })

  # Output - Summary By Year----
  #++++++++++++++++++++++++++++++++++++++++++++++++++++
  output$SummarybyYear <- renderTable({
    table <- SummarySelDataByPort()
    table$First_Visit <- format(table$First_Visit,'%Y-%m-%d')
    table$Last_Visit <- format(table$Last_Visit,'%Y-%m-%d')
    table$Days_In_Port <- format(round(table$Days_In_Port, 0), big.mark='')
    table
  })

  # Output - Summary By Country----
  #++++++++++++++++++++++++++++++++++++++++++++++++++++
  output$SummarybyCountry <- renderDataTable({
    selData() %>%
      filter(is.na(Country) == FALSE) %>%
      mutate(With2 = str_split(With, ',')) %>%
      unnest_longer(c(With2)) %>%
      mutate(With2 = trimws(With2)) %>%
      group_by(Country) %>%
      summarize(Num_Visits = n_distinct(Cruise_Number),
                Num_Ports_In_Country = n_distinct(Port),
                Ports = toString(paste('[',unique(Port), ']\n',sep='')),
                Days_In_Country = n_distinct(Date),
                With = toString(paste('[',unique(With2), ']\n',sep='')),
                Ships = toString(paste('[',unique(Ship), ']\n',sep='')),
                First_Visit = first(Date),
                Last_Visit = last(Date))
  })

  # Output - Summary By Port----
  #++++++++++++++++++++++++++++++++++++++++++++++++++++
  output$SummarybyPort <- renderDataTable({
    tmp <- SummarySelDataByPort()

    tmp %>%
      filter(!Port == 'At Sea')

  })

  # Output - Summary By Cruise----
  #++++++++++++++++++++++++++++++++++++++++++++++++++++
  output$SummarybyCruise <- renderDataTable({
    table1 <- selData() %>%
      mutate(With2 = str_split(With, ',')) %>%
      unnest_longer(c(With2)) %>%
      mutate(With2 = trimws(With2)) %>%
      group_by(Cruise_Number) %>%
      summarize(
        Line = last(Line),
        Ship = last(Ship),
        Nights_Aboard = max(Date)-min(Date),
        Days_Aboard = max(Date)-min(Date) +1,
        With = toString(paste('[',unique(With2), ']\n',sep='')),
        Num_Ports = n_distinct(Port[Port != 'At Sea']),
        Ports = toString(paste('[',unique(Port[Port != 'At Sea']), ']\n',sep='')),
        Num_Sea_Days = n_distinct(Date[Port == 'At Sea']),
        Num_Countries = n_distinct(Country, na.rm=TRUE),
        Countries = toString(paste('[',unique(na.omit(Country)), ']\n',sep='')),
        Start = max(Date),
        End = min(Date),
        Start_Port = first(Port),
        End_Port = last(Port)
      )


  })

  # Output - Ship Data----
  #++++++++++++++++++++++++++++++++++++++++++++++++++++
  output$Ship_Data <- renderDataTable({
    tmp <- Ship_Data() %>%
      mutate(TonPerPass = Tonnage/Capacity,
             LengthPerPass = Length_Feet/Capacity)

  })

  # Output - All Ship MetaData----
  #++++++++++++++++++++++++++++++++++++++++++++++++++++
  output$All_Ship_Data <- renderDataTable({
    tmp <- All_Ship_Data()


  })

  # # Output - DevTable ----
  # #++++++++++++++++++++++++++++++++++++++++++++++++++++
  # output$DevTable <- renderDataTable({
  #   tmp <- MariaDBTest
  # })

}

# Run the app ----
#++++++++++++++++++++++++++++++++++++++++++++++++++++
shinyApp(ui = ui, server = server)
